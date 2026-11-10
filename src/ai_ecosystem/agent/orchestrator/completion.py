"""Operator-declared completion checks, independent of model success claims."""

from __future__ import annotations

from pathlib import Path
import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from ai_ecosystem.agent.verifier import Verifier
from ai_ecosystem.agent.verifier.strategies import ArtifactPropertyStrategy, Finding
from ai_ecosystem.core.persistence import SqliteVerificationRepository


class ArtifactCriterion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["artifact"] = "artifact"
    path: str = Field(min_length=1, max_length=1000)
    contains: str = Field(default="", max_length=2000)
    min_bytes: int = Field(default=1, ge=0, le=1000000)
    expected_sha256: str = Field(default="", pattern=r"^(?:[a-f0-9]{64})?$")
    json_schema: dict | None = None

    @field_validator("json_schema")
    @classmethod
    def bounded_schema(cls, value):
        if value is None:
            return None
        from jsonschema import Draft202012Validator
        from ai_ecosystem.tools.registry.validation import normalize_input_schema
        if len(json.dumps(value)) > 16000:
            raise ValueError("Completion schema too large")
        normalized = normalize_input_schema(value)
        Draft202012Validator.check_schema(normalized)
        return normalized

    @field_validator("path")
    @classmethod
    def confined_relative_path(cls, value: str) -> str:
        if (
            Path(value).is_absolute()
            or ".." in value.replace("\\", "/").split("/")
            or ":" in value
            or "\x00" in value
        ):
            raise ValueError("Completion checks require a workspace-relative file")
        return value


def criteria_data(value) -> list[dict]:
    parsed = TypeAdapter(list[ArtifactCriterion]).validate_python(value)
    if len(parsed) > 16:
        raise ValueError("Too many completion checks")
    return [criterion.model_dump() for criterion in parsed]


class BoundedArtifactStrategy(ArtifactPropertyStrategy):
    def check(self, target, params):
        from ai_ecosystem.security.file_snapshot import read_snapshot
        try:
            data = read_snapshot(target.root, params["path"])
        except FileNotFoundError:
            return Finding(False, [], "Expected artifact is absent")
        except (OSError, ValueError):
            return Finding(None, [], "Could not establish a bounded confined artifact snapshot")
        if len(data) < params.get("min_bytes", 1):
            return Finding(False, [], "Artifact is smaller than the declared minimum")
        if params.get("expected_sha256") and hashlib.sha256(data).hexdigest() != params["expected_sha256"]:
            return Finding(False, [], "Artifact hash does not match the declared content")
        if params.get("json_schema") is not None:
            from jsonschema import Draft202012Validator
            try:
                decoded = json.loads(data)
                if not Draft202012Validator(params["json_schema"]).is_valid(decoded):
                    return Finding(False, [], "Artifact JSON does not satisfy the declared structure")
            except (ValueError, UnicodeDecodeError):
                return Finding(False, [], "Artifact is not valid JSON")
        expected = params.get("contains", "")
        if expected:
            try:
                if expected not in data.decode("utf-8"):
                    return Finding(False, [], "Artifact does not contain the declared expected text")
            except UnicodeDecodeError:
                return Finding(False, [], "Artifact is not valid UTF-8 text")
        return Finding(True, [f"Bounded snapshot: {len(data)} bytes"], "Declared artifact properties satisfied")


def check_completion(runtime, task_id: str, criteria: list[dict], workspace: str):
    validated = criteria_data(criteria)
    verifier = Verifier(
        strategies={ArtifactPropertyStrategy.name: BoundedArtifactStrategy()},
        bus=runtime.bus,
        repository=SqliteVerificationRepository(runtime.db),
    )
    return verifier.verify(
        task_id,
        "operator-completion",
        [],
        [
            {
                "strategy": ArtifactPropertyStrategy.name,
                "params": {k: v for k, v in criterion.items() if k != "kind"},
            }
            for criterion in validated
        ],
        root=workspace,
    )
