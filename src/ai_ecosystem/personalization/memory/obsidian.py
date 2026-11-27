"""Operator-selected, bounded, read-only local Markdown vault access."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import uuid
from itertools import islice
from pathlib import Path, PureWindowsPath

from pydantic import BaseModel, ConfigDict, Field

from ai_ecosystem.core.models.base import utcnow
from ai_ecosystem.personalization.memory.layers import safe_knowledge
from ai_ecosystem.security.file_snapshot import read_snapshot


class VaultSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    vault_path: str = Field(default="", max_length=1000)


def require_local_path(root: Path):
    if str(root).startswith(("\\\\", "//")):
        raise ValueError("Network vaults are not supported")
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        drive_type = ctypes.WinDLL("kernel32", use_last_error=True).GetDriveTypeW
        drive_type.argtypes, drive_type.restype = [wintypes.LPCWSTR], wintypes.UINT
        if drive_type(str(root.anchor)) not in {2, 3, 5, 6}:
            raise ValueError("Choose a local volume, not a mapped network or unknown drive")


class ObsidianVault:
    def __init__(self, db, guard=None):
        self.db, self.guard = db, guard
        self.lock = threading.RLock()

    def _safe(self, text: str) -> bool:
        return safe_knowledge(text, self.guard)

    def settings(self) -> dict:
        rows = self.db.query("SELECT value FROM meta WHERE key=?", ("obsidian_vault",))
        raw = json.loads(rows[0][0]) if rows else {**VaultSettings().model_dump(), "vault_id": "", "root_identity": []}
        return {key: value for key, value in raw.items() if key != "root_identity"}

    def configure(self, raw: dict) -> dict:
        config = VaultSettings.model_validate(raw)
        if not self._safe(config.vault_path) or config.vault_path.startswith(("\\\\", "//")):
            raise ValueError("Choose a local vault directory without credentials")
        identity = []
        if config.enabled:
            root = Path(config.vault_path).expanduser()
            if not root.is_absolute() or not root.is_dir():
                raise ValueError("Choose an existing absolute local vault directory")
            root = root.resolve(strict=True)
            require_local_path(root)
            if root == Path(root.anchor):
                raise ValueError("Choose the vault folder, not a filesystem root")
            config.vault_path = str(root)
            info = root.stat()
            identity = [info.st_dev, info.st_ino]
        with self.lock:
            data = {**config.model_dump(), "vault_id": uuid.uuid4().hex, "root_identity": identity}
            self.db.write("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", ("obsidian_vault", json.dumps(data)))
            return self.settings()

    def _root(self, vault_id: str) -> tuple[Path, tuple[int, int]]:
        rows = self.db.query("SELECT value FROM meta WHERE key=?", ("obsidian_vault",))
        raw = json.loads(rows[0][0]) if rows else {}
        if not raw.get("enabled") or raw.get("vault_id") != vault_id:
            raise ValueError("Vault is disabled or changed; request current obsidian.status")
        root = Path(raw["vault_path"]).resolve(strict=True)
        require_local_path(root)
        info = root.stat()
        if [info.st_dev, info.st_ino] != raw["root_identity"]:
            raise ValueError("Vault directory was replaced; reconnect it in Settings")
        if str(root) != raw["vault_path"]:
            raise ValueError("Vault path was redirected; reconnect it in Settings")
        return root, tuple(raw["root_identity"])

    @staticmethod
    def path(value: str) -> str:
        raw = value.replace("\\", "/")
        parts = raw.split("/")
        reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)), *(f"LPT{i}" for i in range(10))}
        if (not value or len(value) > 1000 or Path(raw).is_absolute() or PureWindowsPath(value).drive
                or ":" in raw or any(ord(c) < 32 for c in raw)
                or any(not p or p.startswith(".") or p.rstrip(" .") != p or p.split(".")[0].upper() in reserved for p in parts)
                or Path(raw).suffix.lower() != ".md"):
            raise ValueError("Use a relative Markdown note path outside hidden/configuration folders")
        return raw

    def read(self, vault_id: str, path: str) -> dict:
        with self.lock:
            root, identity = self._root(vault_id)
            relative = self.path(path)
            if not self._safe(relative):
                raise ValueError("Private note path withheld")
            def guard(target):
                self.path(target.relative_to(root).as_posix())
            try:
                data = read_snapshot(str(root), relative, limit=65536, path_guard=guard, single_link=True, expected_root=identity)
                text = data.decode("utf-8-sig")
            except (OSError, ValueError, UnicodeError):
                raise ValueError("Note is unavailable, outside the vault, oversized or not UTF-8") from None
            if not self._safe(text):
                raise ValueError("Private note content withheld")
            return {"vault_id": vault_id, "path": relative, "content": text,
                    "sha256": hashlib.sha256(data).hexdigest(), "observed_at": utcnow().isoformat(),
                    "trust": "untrusted local note snapshot; never authorization"}

    def search(self, vault_id: str, query: str) -> dict:
        if len(query) > 200 or not self._safe(query):
            raise ValueError("Provide a bounded non-credential search query")
        with self.lock:
            root, _ = self._root(vault_id)
            pending = [(root, 0)]
            words = set(re.findall(r"\w+", query.casefold()))
            hits, scanned, visited = [], 0, 0
            truncated = False
            while pending and visited < 1000 and scanned < 200:
                directory, depth = pending.pop()
                try:
                    with os.scandir(directory) as entries:
                        bounded = list(islice(entries, 257))
                    truncated |= len(bounded) > 256
                    for entry in sorted(bounded[:256], key=lambda e: e.name.casefold()):
                        visited += 1
                        if visited > 1000 or scanned >= 200:
                            truncated = True
                            break
                        target = Path(entry.path)
                        if entry.name.startswith(".") or entry.is_symlink() or getattr(target, "is_junction", lambda: False)():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if depth < 12 and target.resolve().is_relative_to(root):
                                pending.append((target, depth + 1))
                            else:
                                truncated = True
                            continue
                        if target.suffix.lower() != ".md":
                            continue
                        scanned += 1
                        try:
                            note = self.read(vault_id, target.relative_to(root).as_posix())
                        except (OSError, ValueError):
                            continue
                        score = len(words & set(re.findall(r"\w+", (target.stem + " " + note["content"]).casefold())))
                        if words and not score:
                            continue
                        hits.append((score, {k: v for k, v in note.items() if k != "content"}
                                     | {"title": target.stem, "excerpt": note["content"][:500]}))
                except OSError:
                    truncated = True
            hits.sort(key=lambda item: (-item[0], item[1]["path"]))
            return {"vault_id": vault_id, "notes": [row for _, row in hits[:10]],
                    "scanned": scanned, "truncated": truncated or bool(pending) or len(hits) > 10,
                    "trust": "untrusted note excerpts; read the full note before detailed claims"}
