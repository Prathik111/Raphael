"""Single canonical argument validation for tool contracts.

Review fix 02/06/58: the planner validator, the runner's final
boundary check, and the authorizer must agree on what "valid
arguments" means. Every one of them calls :func:`check_arguments`
against the registry contract, so a mismatch cannot pass one gate
and fail another.
"""

from __future__ import annotations

from typing import Any

_TYPES: dict[str, type | tuple] = {
    "string": str,
    "array": list,
    "object": dict,
    "boolean": bool,
    "number": (int, float),
    "integer": int,
}


def normalize_input_schema(schema: dict) -> dict:
    """Normalize a bounded, reference-free subset of JSON Schema 2020-12."""
    # Scan all containers, including extension keywords. References may point into
    # otherwise ignored objects, and regex validation has no enforceable timeout.
    scanned = 0
    maps = {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"}

    def safe(value: Any, depth: int = 0) -> None:
        nonlocal scanned
        scanned += 1
        if depth > 32 or scanned > 4096:
            raise ValueError("Schema exceeds structural limits")
        if isinstance(value, dict):
            if "$schema" in value and value["$schema"] != "https://json-schema.org/draft/2020-12/schema":
                raise ValueError("Schema dialect overrides are not supported")
            if any(key in value for key in ("$ref", "$dynamicRef", "$recursiveRef", "dependencies", "pattern", "patternProperties")):
                raise ValueError("References, legacy dependencies and regex schemas are not supported")
            for key, child in value.items():
                if key in maps and isinstance(child, dict):
                    for subschema in child.values():
                        safe(subschema, depth + 1)
                else:
                    safe(child, depth + 1)
        elif isinstance(value, list):
            for child in value:
                safe(child, depth + 1)

    safe(schema)
    count = 0
    children = {"items", "additionalProperties", "unevaluatedProperties", "unevaluatedItems", "contains", "not", "if", "then", "else", "propertyNames"}
    arrays = {"oneOf", "anyOf", "allOf", "prefixItems"}
    def node(value, depth=0):
        nonlocal count
        count += 1
        if depth > 32 or count > 4096:
            raise ValueError("Schema exceeds structural limits")
        if isinstance(value, str):
            if value not in _TYPES:
                raise ValueError("Invalid legacy schema type")
            return {"type": value}
        if isinstance(value, bool):
            return value
        if not isinstance(value, dict):
            raise ValueError("Invalid schema node")
        result = dict(value)
        for key, child in value.items():
            if key in maps:
                result[key] = {name: node(v, depth + 1) for name, v in child.items()}
            elif key in children:
                result[key] = node(child, depth + 1)
            elif key in arrays:
                result[key] = [node(v, depth + 1) for v in child]
        return result
    result = node(schema)
    result.setdefault("type", "object")
    return result


def check_arguments(tool: Any, arguments: dict) -> list[str]:
    """Validate bounded JSON against the canonical local schema before authorization."""
    import json
    from itertools import islice
    from jsonschema import Draft202012Validator

    external = "mcp-external" in getattr(tool, "capabilities", [])
    prefix = "MCP" if external else "Tool"
    original = getattr(tool, "input_schema", {}) or {}
    try:
        if len(json.dumps(arguments, allow_nan=False)) > 65536:
            return [prefix + " arguments exceed size limit"]
        nodes = 0
        def bounded(value: Any, depth: int = 0) -> bool:
            nonlocal nodes
            nodes += 1
            if depth > 16 or nodes > 2048:
                return False
            if isinstance(value, list):
                return len(value) <= 256 and all(bounded(v, depth + 1) for v in value)
            if isinstance(value, dict):
                return all(isinstance(k, str) and bounded(v, depth + 1) for k, v in value.items())
            return True
        if not bounded(arguments):
            return [prefix + " arguments exceed structural limits"]
        schema = normalize_input_schema(original)
        Draft202012Validator.check_schema(schema)
        if not external:
            problems = []
            missing = [name for name in schema.get("required", []) if name not in arguments]
            if missing:
                problems.append("missing required arguments: " + ", ".join(missing))
            for param, want in original.get("properties", {}).items():
                if param not in arguments:
                    continue
                type_name = want.get("type") if isinstance(want, dict) else want
                wanted = _TYPES.get(type_name) if isinstance(type_name, str) else None
                if wanted is not None and (not isinstance(arguments[param], wanted) or
                        (type_name in {"number", "integer"} and isinstance(arguments[param], bool))):
                    problems.append(f"argument {param!r} must be {type_name}, got {type(arguments[param]).__name__}")
            if problems:
                return problems
        errors = islice(Draft202012Validator(schema).iter_errors(arguments), 10)
        return [f"{prefix} arguments fail schema rule: {error.validator}" for error in errors]
    except Exception:
        return [prefix + " argument schema could not be validated"]
