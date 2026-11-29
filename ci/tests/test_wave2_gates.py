"""Adversarial CI gate tests for secret scan, data inventory, and OpenAPI diff."""

import copy

import pytest

from ci.check_data_inventory import extract_schema_columns, validate_inventory
from ci.check_openapi import canonical_openapi, diff_openapi
from ci.check_secrets import scan_texts


def test_secret_scanner_blocks_canary_secrets_and_tracked_env():
    assert scan_texts({"src/app.py": "ok = True"}) == []
    assert scan_texts({".env": "SECRET=1"})
    assert scan_texts({".env.example": "SECRET=placeholder"}) == []
    canary = "CANARY_SECRET_" + "ABCDEFGH1234"
    findings = scan_texts({"notes.txt": f"leak={canary}"})
    assert len(findings) == 1 and findings[0]["rule"] == "canary_secret"


def test_data_inventory_rejects_unclassified_migration_column():
    ddl = """
    CREATE TABLE IF NOT EXISTS sample_table (
        id UUID PRIMARY KEY,
        extra_secret TEXT NOT NULL
    )
    \"\"\"
    ALTER TABLE sample_table ADD COLUMN IF NOT EXISTS added_later INTEGER
    """
    cols = extract_schema_columns([ddl])
    assert cols == {"sample_table": {"id", "extra_secret", "added_later"}}
    with pytest.raises(ValueError, match="Unclassified persisted database columns"):
        validate_inventory(
            cols,
            {
                "classes": ["operational", "credential"],
                "tables": {"sample_table": {"columns": {"id": "operational"}}},
            },
        )


def test_openapi_diff_blocks_breaking_endpoint_or_field_removal():
    live = canonical_openapi()
    broken = copy.deepcopy(live)
    broken["paths"].pop("/api/catalog")
    changes = diff_openapi(live, broken)
    assert any("Removed endpoint path: /api/catalog" in msg for msg in changes)

    req_added = copy.deepcopy(live)
    op = req_added["paths"]["/api/experiments"]["post"]
    ref = op["requestBody"]["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]
    req_added["components"]["schemas"][ref]["required"].append("unexpected_new_required")
    req_changes = diff_openapi(live, req_added)
    assert any("Added required fields" in msg for msg in req_changes)
