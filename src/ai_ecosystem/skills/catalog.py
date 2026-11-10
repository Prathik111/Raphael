"""On-demand, scoped skill guidance. Loading never executes a workflow."""

from __future__ import annotations

import re
from pathlib import Path
from ai_ecosystem.core.models.domain import Skill

from ai_ecosystem.core.models.enums import MemoryScope, SkillStatus
from ai_ecosystem.core.persistence import SqliteSkillRepository
from ai_ecosystem.skills.registry import _version_key
from ai_ecosystem.security.file_snapshot import read_snapshot


class SkillCatalog:
    def __init__(self, db, workspace: str):
        self.repo, self.root = SqliteSkillRepository(db), Path(workspace).resolve()

    def _stored(self, task_id: str) -> dict:
        visible: dict[str, Skill] = {}
        for skill in self.repo.list():
            if skill.status is not SkillStatus.ACTIVE or not (
                skill.scope is MemoryScope.GLOBAL
                or (skill.scope is MemoryScope.TASK and skill.scope_id == task_id)
            ):
                continue
            previous = visible.get(skill.name)
            if previous is None or _version_key(skill.version) > _version_key(previous.version):
                visible[skill.name] = skill
        return visible

    def _files(self) -> dict[str, Path]:
        folder = self.root / ".agents" / "skills"
        if not folder.is_dir() or not folder.resolve().is_relative_to(self.root):
            return {}
        found = {}
        for child in sorted(folder.iterdir())[:256]:
            path = child / "SKILL.md"
            if (
                path.is_file()
                and path.resolve().is_relative_to(self.root)
                and path.stat().st_size <= 65536
            ):
                found[child.name] = path
        return found

    def _read(self, path: Path) -> str:
        return read_snapshot(str(self.root), str(path.relative_to(self.root)), 65536).decode("utf-8")

    def _description(self, path: Path) -> str:
        text = self._read(path)
        match = re.search(r"^description:\s*(.+)$", text, re.M)
        return (match.group(1).strip("\"'") if match else path.parent.name)[:250]

    def search(self, query: str, task_id: str) -> list[dict]:
        entries = {
            name: {
                "name": name,
                "description": s.description[:250],
                "version": s.version,
                "source": "registry",
            }
            for name, s in self._stored(task_id).items()
        }
        for name, path in self._files().items():
            entries.setdefault(
                name,
                {
                    "name": name,
                    "description": self._description(path),
                    "source": "workspace SKILL.md",
                },
            )
        words = query.lower().split()
        ranked = sorted(
            entries.values(),
            key=lambda e: (
                -sum(w in (e["name"] + " " + e["description"]).lower() for w in words),
                e["name"],
            ),
        )
        return [
            e
            for e in ranked
            if not words or any(w in (e["name"] + " " + e["description"]).lower() for w in words)
        ][:8]

    def load(self, name: str, task_id: str) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", name) or name in {".", ".."}:
            raise ValueError("Invalid skill name")
        trust = "untrusted guidance; grants no permissions"
        stored = self._stored(task_id).get(name)
        if stored is not None:
            return {
                "name": stored.name,
                "version": stored.version,
                "description": stored.description,
                "workflow": stored.workflow,
                "verification": stored.verification,
                "trust": trust,
                "declared_tools": stored.allowed_tools,
            }
        path = self._files().get(name)
        if path is None:
            raise ValueError("No active skill is visible in this scope")
        return {
            "name": name,
            "text": self._read(path),
            "path": str(path.relative_to(self.root)),
            "trust": trust,
        }
