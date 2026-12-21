"""Deterministic OpenAPI linter for Bot Bridge public responses.

Checks that no public response schema exposes private estimator, reserve, or
model-identity properties. Standard library only.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

_FORBIDDEN_PATTERNS = (
    ("estimator", re.compile(r"estimator|estimate_internal|internal_estimate")),
    ("reserve", re.compile(r"reserve")),
    (
        "model-identity",
        re.compile(
            r"model_?(id|name|version|hash|family|identity|slug|checkpoint)"
            r"|llm|backend_model|served_by_model|engine_model"
        ),
    ),
)


@dataclass(frozen=True)
class Finding:
    category: str
    path: str
    property_name: str
    message: str

    def to_dict(self) -> Dict[str, str]:
        return {
            "category": self.category,
            "path": self.path,
            "property": self.property_name,
            "message": self.message,
        }


def _normalize(name: str) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name))
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def classify_property(name: str) -> Optional[str]:
    """Return the forbidden category for a property name, or None."""
    norm = _normalize(name)
    for category, pattern in _FORBIDDEN_PATTERNS:
        if pattern.search(norm):
            return category
    return None


def _resolve(spec: Dict[str, Any], ref: str) -> Any:
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return None
    node: Any = spec
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return None
    return node


def _walk(spec, schema, path, findings, seen_refs):
    if not isinstance(schema, dict):
        return
    ref = schema.get("$ref")
    if ref is not None:
        if ref in seen_refs:
            return
        target = _resolve(spec, ref)
        if target is None:
            findings.append(Finding("unresolved-ref", path, str(ref), "unresolved $ref: %s" % ref))
            return
        _walk(spec, target, path, findings, seen_refs | {ref})
        return
    props = schema.get("properties")
    if isinstance(props, dict):
        for name in sorted(props, key=str):
            child = "%s.%s" % (path, name)
            cat = classify_property(name)
            if cat:
                findings.append(
                    Finding(cat, child, str(name), "private %s property exposed in public response" % cat)
                )
            _walk(spec, props[name], child, findings, seen_refs)
    for key in ("items", "additionalProperties", "not"):
        if isinstance(schema.get(key), dict):
            _walk(spec, schema[key], path + "[]" if key == "items" else path, findings, seen_refs)
    for key in ("allOf", "anyOf", "oneOf"):
        subs = schema.get(key)
        if isinstance(subs, list):
            for i, sub in enumerate(subs):
                _walk(spec, sub, "%s/%s[%d]" % (path, key, i), findings, seen_refs)
    req = schema.get("required")
    if isinstance(req, list):
        for name in sorted(x for x in req if isinstance(x, str)):
            cat = classify_property(name)
            if cat and not (isinstance(props, dict) and name in props):
                findings.append(
                    Finding(cat, "%s.%s" % (path, name), name, "private %s property exposed in public response" % cat)
                )


def _iter_responses(spec: Dict[str, Any]) -> Iterable:
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return
    for p in sorted(paths, key=str):
        item = paths[p]
        if not isinstance(item, dict):
            continue
        for method in HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            responses = op.get("responses")
            if not isinstance(responses, dict):
                continue
            for code in sorted(responses, key=str):
                resp = responses[code]
                if isinstance(resp, dict) and "$ref" in resp:
                    resp = _resolve(spec, resp["$ref"])
                if not isinstance(resp, dict):
                    continue
                base = "%s %s %s" % (method.upper(), p, code)
                content = resp.get("content")
                if isinstance(content, dict):
                    for media in sorted(content, key=str):
                        mt = content[media]
                        if isinstance(mt, dict):
                            yield "%s %s" % (base, media), mt.get("schema")
                if "schema" in resp:  # Swagger 2.0
                    yield base, resp["schema"]
                headers = resp.get("headers")
                if isinstance(headers, dict):
                    for h in sorted(headers, key=str):
                        yield "%s header:%s" % (base, h), {"properties": {h: {}}}


def lint_openapi(spec: Dict[str, Any]) -> List[Finding]:
    """Lint a parsed OpenAPI document; returns sorted, de-duplicated findings."""
    if not isinstance(spec, dict):
        raise TypeError("spec must be a dict")
    findings: List[Finding] = []
    for where, schema in _iter_responses(spec):
        _walk(spec, schema, where, findings, frozenset())
    return sorted(set(findings), key=lambda f: (f.path, f.category, f.property_name, f.message))


def lint_openapi_json(text: str) -> List[Finding]:
    return lint_openapi(json.loads(text))


def main(argv: Optional[List[str]] = None) -> int:
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: bot_bridge_openapi_linter SPEC.json")
        return 2
    with open(args[0], "r", encoding="utf-8") as fh:
        findings = lint_openapi(json.load(fh))
    print(json.dumps([f.to_dict() for f in findings], indent=2, sort_keys=True))
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
