"""Filename search confined to operator-selected local directories."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from difflib import SequenceMatcher
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from ai_ecosystem.core.models.domain import Tool, ToolResult
from ai_ecosystem.core.models.enums import RiskLevel
from ai_ecosystem.personalization.memory.layers import safe_knowledge
from ai_ecosystem.personalization.memory.obsidian import require_local_path
from ai_ecosystem.security.file_snapshot import _opened_path
from ai_ecosystem.tools.registry.runner import current_tool_context

FILE_SEARCH = "filesystem.search"
MAX_ENTRIES = 10_000
MAX_MATCHES = 8
MAX_DEPTH = 16
SCAN_SECONDS = 4
MAX_PATH_LENGTH = 512
WINDOWS_EXCLUDED_ATTRIBUTES = (
    stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
)


class DirectoryChangedError(ValueError):
    """The selected directory tree changed while being enumerated."""


class FileSearchSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folders: list[str] = Field(max_length=12)


def _link_or_hidden(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & WINDOWS_EXCLUDED_ATTRIBUTES)


def _directory_fd(path: Path) -> int:
    if sys.platform != "win32":
        return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)

    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel.CreateFileW
    create_file.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    create_file.restype = wintypes.HANDLE
    # List directory with read sharing only. Holding this handle keeps the
    # directory from being renamed or opened for writes while scanning by path.
    list_directory = share_read = 0x1
    open_existing = 3
    open_directory_without_following_reparse_point = 0x02000000 | 0x00200000
    handle = create_file(
        str(path), list_directory, share_read, None, open_existing,
        open_directory_without_following_reparse_point, None,
    )
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY)
    except OSError:
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle(handle)
        raise


@contextmanager
def _directory(path: Path, identity: tuple[int, int]):
    before = path.lstat()
    if _link_or_hidden(before) or (before.st_dev, before.st_ino) != identity:
        raise DirectoryChangedError("Directory changed or is a link")
    fd = _directory_fd(path)
    try:
        opened = _opened_path(fd)
        if opened != path or (sys.platform != "win32" and not os.path.samestat(before, os.fstat(fd))):
            raise DirectoryChangedError("Directory changed during open")
        current = path.lstat()
        if not os.path.samestat(before, current) or _link_or_hidden(current):
            raise DirectoryChangedError("Directory changed during open")
        yield fd
        if _opened_path(fd) != path:
            raise DirectoryChangedError("Directory moved during search")
    finally:
        os.close(fd)


class LocalFileSearch:
    def __init__(self, db, guard=None):
        self.db, self.guard = db, guard
        self.lock = threading.RLock()
        rows = db.query("SELECT value FROM meta WHERE key=?", ("local_file_search",))
        self.roots = json.loads(rows[0][0]) if rows else {}

    def settings(self) -> dict:
        with self.lock:
            return {"folders": [str(root["path"]) for root in self.roots.values()]}

    def scopes(self) -> list[dict]:
        with self.lock:
            return [{"folder_id": key, "name": Path(root["path"]).name}
                    for key, root in self.roots.items()
                    if safe_knowledge(str(root["path"]), self.guard)]

    def configure(self, raw: dict) -> dict:
        settings = FileSearchSettings.model_validate(raw)
        roots = {}
        for value in settings.folders:
            if (not value or len(value) > 1000 or any(ord(c) < 32 for c in value)
                    or not safe_knowledge(value, self.guard)):
                raise ValueError("Invalid folder")
            path = Path(value)
            if not path.is_absolute():
                raise ValueError("An absolute local folder is required")
            require_local_path(path)
            if (path != path.resolve(strict=True) or path == Path(path.anchor)
                    or any(part.startswith(".") for part in path.parts[1:])):
                raise ValueError("Choose a visible local folder, without links")
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or _link_or_hidden(info):
                raise ValueError("Choose an existing visible folder")
            with _directory(path, (info.st_dev, info.st_ino)):
                roots[path] = {"path": str(path), "identity": [info.st_dev, info.st_ino]}
        with self.lock:
            fresh = {uuid.uuid4().hex: root for root in roots.values()}
            self.db.write("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)",
                          ("local_file_search", json.dumps(fresh)))
            self.roots = fresh
            return self.settings()

    def guard_arguments(self, arguments: dict) -> str | None:
        # Read the scope under lock, then run the current model's privacy
        # guards outside it. The executing handler checks the scope again.
        with self.lock:
            root = self.roots.get(str(arguments.get("folder_id", "")))
        if root is None:
            return "File search folder access was removed or changed. Use a current folder ID."
        if not safe_knowledge(json.dumps(arguments), self.guard):
            return "Private file search arguments withheld."
        return None

    def search(self, arguments: dict) -> ToolResult:
        _, token = current_tool_context()
        folder_id = arguments["folder_id"]
        query = arguments["query"].strip().casefold()
        extension = arguments.get("extension", "").lstrip(".").casefold()
        if (not query or any(c in query for c in "/\\") or any(ord(c) < 32 for c in query)
                or self.guard_arguments(arguments)):
            return ToolResult(success=False, error="Use a current allowed folder and a filename fragment.")
        if extension and not re.fullmatch(r"[a-z0-9]{1,16}", extension):
            return ToolResult(success=False, error="Use a file extension such as exe or pdf.")
        with self.lock:
            root = self.roots.get(folder_id)
        if root is None:
            return ToolResult(success=False, error="File search folder access was removed or changed.")
        path, identity = Path(root["path"]), tuple(root["identity"])
        deadline = time.monotonic() + SCAN_SECONDS
        matches: list[str] = []
        similar: list[tuple[float, str]] = []
        visited, incomplete = 0, False

        def scan(directory: Path, directory_id: tuple[int, int], depth: int) -> None:
            nonlocal visited, incomplete
            with _directory(directory, directory_id) as fd, os.scandir(directory if sys.platform == "win32" else fd) as entries:
                for entry in entries:
                    if (visited >= MAX_ENTRIES or len(matches) >= MAX_MATCHES
                            or time.monotonic() >= deadline or (token and token.cancelled)):
                        incomplete = True
                        return
                    visited += 1
                    if entry.name.startswith("."):
                        continue
                    candidate = directory / entry.name
                    try:
                        info = candidate.lstat() if sys.platform == "win32" else entry.stat(follow_symlinks=False)
                        if _link_or_hidden(info) or info.st_dev != identity[0]:
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            if depth >= MAX_DEPTH:
                                incomplete = True
                            else:
                                scan(candidate, (info.st_dev, info.st_ino), depth + 1)
                            continue
                    except OSError:
                        incomplete = True
                        continue
                    if not stat.S_ISREG(info.st_mode) or (extension and candidate.suffix.casefold() != "." + extension):
                        continue
                    if info.st_nlink != 1:
                        continue
                    exact = query in entry.name.casefold()
                    if exact:
                        matches.append(str(candidate))
                    elif not matches and len(query) >= 5:
                        names = re.split(r"[\W_]+", candidate.stem.casefold())
                        score = max((SequenceMatcher(None, query, name[:len(query)]).ratio() for name in names), default=0)
                        if score >= 0.8:
                            similar.append((score, str(candidate)))

        try:
            scan(path, identity, 0)
        except (OSError, ValueError):
            return ToolResult(success=False, error="The selected folder is unavailable or changed. Save it again in Settings → File search.")
        if token and token.cancelled:
            return ToolResult(success=False, error="File search was cancelled.")
        def visible(value: str) -> bool:
            nonlocal incomplete
            if len(value) > MAX_PATH_LENGTH or not safe_knowledge(value, self.guard):
                incomplete = True
                return False
            return True

        exact_paths = sorted(value for value in matches if visible(value))
        similar_paths = []
        if not matches:
            ranked = sorted(similar, key=lambda item: (-item[0], item[1]))
            similar_paths = [value for _, value in ranked[:MAX_MATCHES] if visible(value)]
            incomplete |= len(ranked) > MAX_MATCHES
        with self.lock:
            if folder_id not in self.roots:
                return ToolResult(success=False, error="File search folder access changed during the search.")
        return ToolResult(success=True, output={
            "paths": exact_paths, "similar_paths": similar_paths, "partial": incomplete,
        })

    def tool(self) -> Tool:
        return Tool(
            name=FILE_SEARCH,
            description="Search filenames recursively in an allowed local folder. Use a literal filename fragment, optionally filter by extension. Returns observed paths and possible spelling matches. Requires approval.",
            input_schema={
                "type": "object", "additionalProperties": False, "required": ["folder_id", "query"],
                "properties": {
                    "folder_id": {"type": "string", "minLength": 32, "maxLength": 32},
                    "query": {"type": "string", "minLength": 1, "maxLength": 128},
                    "extension": {"type": "string", "minLength": 1, "maxLength": 17},
                },
            },
            observation_only=True, requires_approval=True,
            risk_level=RiskLevel.HIGH, capabilities=["filesystem.read"], timeout_s=10,
        )
