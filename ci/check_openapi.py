"""Snapshot and validate ClashBolt OpenAPI contract against breaking changes."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete"})


def canonical_openapi() -> dict:
    """Extract the sorted OpenAPI 3.x document from ClashBolt's FastAPI app."""
    from clashbolt.api import create_app

    return create_app().openapi()


def _response_props(doc: dict, schema_ref_or_obj: object, seen: set[str] | None = None) -> set[str]:
    if not isinstance(schema_ref_or_obj, dict):
        return set()
    seen = seen or set()
    if "$ref" in schema_ref_or_obj:
        ref = schema_ref_or_obj["$ref"]
        name = ref.rsplit("/", 1)[-1]
        if name in seen:
            return set()
        seen.add(name)
        target = doc.get("components", {}).get("schemas", {}).get(name, {})
        return _response_props(doc, target, seen)
    props = set(schema_ref_or_obj.get("properties", {}).keys())
    for branch in (*schema_ref_or_obj.get("anyOf", ()), *schema_ref_or_obj.get("allOf", ())):
        props |= _response_props(doc, branch, seen)
    return props


def _required_req_fields(doc: dict, op: dict) -> set[str]:
    body = op.get("requestBody", {})
    schema = body.get("content", {}).get("application/json", {}).get("schema", {})
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        schema = doc.get("components", {}).get("schemas", {}).get(name, {})
    return set(schema.get("required", []))


def diff_openapi(baseline: dict, current: dict) -> list[str]:
    """Return human-readable breaking API changes between baseline snapshot and live app."""
    breaking: list[str] = []
    base_ver = baseline.get("info", {}).get("version")
    curr_ver = current.get("info", {}).get("version")
    base_paths = baseline.get("paths", {})
    curr_paths = current.get("paths", {})

    for path, methods in sorted(base_paths.items()):
        if path not in curr_paths:
            breaking.append(f"Removed endpoint path: {path}")
            continue
        for method, base_op in sorted(methods.items()):
            if method.lower() not in HTTP_METHODS:
                continue
            curr_op = curr_paths[path].get(method)
            if not isinstance(curr_op, dict):
                breaking.append(f"Removed operation: {method.upper()} {path}")
                continue
            curr_req = _required_req_fields(current, curr_op)
            base_req = _required_req_fields(baseline, base_op)
            added_req = curr_req - base_req
            if added_req:
                breaking.append(
                    f"Added required fields {sorted(added_req)} on {method.upper()} {path}"
                )
            base_200 = (
                base_op.get("responses", {})
                .get("200", base_op.get("responses", {}).get("201", {}))
            )
            curr_200 = (
                curr_op.get("responses", {})
                .get("200", curr_op.get("responses", {}).get("201", {}))
            )
            b_schema = base_200.get("content", {}).get("application/json", {}).get("schema", {})
            c_schema = curr_200.get("content", {}).get("application/json", {}).get("schema", {})
            removed_props = _response_props(baseline, b_schema) - _response_props(current, c_schema)
            if removed_props:
                breaking.append(
                    f"Removed response field(s) {sorted(removed_props)} on {method.upper()} {path}"
                )
    if breaking and base_ver == curr_ver:
        return [f"[version={curr_ver} unchanged] {msg}" for msg in breaking]
    return breaking


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check or write ClashBolt OpenAPI snapshot")
    parser.add_argument("--snapshot", type=Path, default=Path("docs/openapi.snapshot.json"))
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)

    live = canonical_openapi()
    if args.write:
        args.snapshot.parent.mkdir(parents=True, exist_ok=True)
        args.snapshot.write_text(
            json.dumps(live, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        info = {"snapshot_written": str(args.snapshot), "paths": len(live.get("paths", {}))}
        print(json.dumps(info))
        return 0

    if not args.snapshot.is_file():
        print(f"Missing OpenAPI snapshot: {args.snapshot}", file=sys.stderr)
        return 1
    baseline = json.loads(args.snapshot.read_text(encoding="utf-8"))
    breaking = diff_openapi(baseline, live)
    if breaking:
        print(json.dumps({"breaking_changes": breaking}, sort_keys=True), file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "status": "OPENAPI_COMPATIBLE",
                "snapshot_paths": len(baseline.get("paths", {})),
                "live_paths": len(live.get("paths", {})),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
