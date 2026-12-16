"""Pure helpers: compare a running app's OpenAPI document with the architect's spec, and build sample requests."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

METHODS = ("get", "post", "put", "patch", "delete")
FIXED_UUID = "00000000-0000-4000-8000-000000000001"


def norm(path: str) -> str:
    """'/a/{id}' and '/a/:id' compare equal; trailing slash ignored."""
    p = re.sub(r"\{[^}/]+\}", "{}", path)
    p = re.sub(r"(?<=/):[A-Za-z_]\w*", "{}", p)
    return p.rstrip("/") or "/"


def app_routes(openapi: dict) -> set[tuple[str, str]]:
    return {(m.upper(), norm(p)) for p, ops in openapi.get("paths", {}).items() for m in ops if m in METHODS}


def conformance(spec_endpoints, openapi: dict) -> list[str]:
    """Spec endpoints the running app does not serve (method + path), as readable lines."""
    have = app_routes(openapi)
    return [f"{e.method} {e.path}" for e in spec_endpoints if (e.method.upper(), norm(e.path)) not in have]


def resolve(schema: dict, root: dict) -> dict:
    seen = 0
    while isinstance(schema, dict) and "$ref" in schema and seen < 20:
        node = root
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node[part]
        schema, seen = node, seen + 1
    return schema


def _string(schema: dict, now: datetime) -> str:
    fmt = schema.get("format")
    later = now + timedelta(days=2)
    if fmt == "date-time":
        return later.strftime("%Y-%m-%dT%H:%M:%SZ")
    if fmt == "date":
        return later.strftime("%Y-%m-%d")
    if fmt == "email":
        return "smoke@example.com"
    if fmt == "uuid":
        return FIXED_UUID
    if fmt in ("uri", "url"):
        return "https://example.com"
    n = max(int(schema.get("minLength", 1)), 1)
    s = ("a" * n)[: int(schema.get("maxLength", n))]
    pat = schema.get("pattern")
    if pat and not re.search(pat, s):
        for cand in ("a", "1", "#112233", "+911234567890", "2026-12-18", "abc123", "09:00", "MO"):
            if re.search(pat, cand):
                return cand
    return s


def sample(schema: dict, root: dict, now: datetime | None = None, depth: int = 0):
    """A minimal valid-looking value for a JSON schema (required properties only)."""
    now = now or datetime.now(timezone.utc)
    if depth > 6 or not isinstance(schema, dict):
        return None
    schema = resolve(schema, root)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    if "allOf" in schema:
        merged: dict = {"type": "object", "properties": {}, "required": []}
        for part in schema["allOf"]:
            part = resolve(part, root)
            merged["properties"].update(part.get("properties", {}))
            merged["required"] += part.get("required", [])
        return sample(merged, root, now, depth + 1)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [o for o in schema[key] if resolve(o, root).get("type") != "null"]
            return sample(options[0], root, now, depth + 1) if options else None
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), None)
    if t == "string":
        return _string(schema, now)
    if t in ("integer", "number"):
        v = max(1, schema.get("minimum", 1), schema.get("exclusiveMinimum", 0) + 1 if "exclusiveMinimum" in schema else 1)
        if "maximum" in schema:
            v = min(v, schema["maximum"])
        return int(v) if t == "integer" else float(v)
    if t == "boolean":
        return True
    if t == "array":
        return [sample(schema.get("items", {}), root, now, depth + 1)] if schema.get("minItems", 0) else []
    if t == "object" or "properties" in schema:
        props = schema.get("properties", {})
        return {k: sample(props[k], root, now, depth + 1) for k in schema.get("required", []) if k in props}
    return schema.get("default")


def build_request(path: str, operation: dict, root: dict, headers: dict[str, str]):
    """(concrete_path, query, body_or_None, headers) for one operation, using only required inputs."""
    query, hdrs, url = {}, {}, path
    given = {k.lower(): v for k, v in headers.items()}
    for p in operation.get("parameters", []):
        p = resolve(p, root)
        loc, name = p.get("in"), p.get("name", "")
        if loc == "path":
            val = sample(p.get("schema", {"type": "string"}), root)
            url = url.replace("{" + name + "}", str(val if val is not None else 1))
        elif loc == "query" and p.get("required"):
            query[name] = sample(p.get("schema", {}), root)
        elif loc == "header" and p.get("required") and name.lower() in given:
            hdrs[name] = given[name.lower()]
    for k, v in headers.items():  # auth headers are sent everywhere; harmless where unused
        hdrs.setdefault(k, v)
    body = None
    content = operation.get("requestBody", {}).get("content", {})
    if "application/json" in content:
        body = sample(content["application/json"].get("schema", {}), root)
    return url, query, body, hdrs
