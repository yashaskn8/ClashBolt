"""Verify 100% of persisted SQL schema columns appear in DATA_CLASSIFICATION.json."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SCHEMA_SOURCES = (
    "backend/clashbolt/store.py",
    "backend/clashbolt/policy.py",
    "backend/clashbolt/accounts.py",
)

CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-z_][a-z0-9_]*)\s*\((.*?)\)\s*(?:\"\"\"|''')",
    re.DOTALL | re.IGNORECASE,
)
ALTER_ADD_RE = re.compile(
    r"ALTER\s+TABLE\s+([a-z_][a-z0-9_]*)\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+([a-z_][a-z0-9_]*)",
    re.IGNORECASE,
)
SQL_KEYWORDS = frozenset({"PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "CONSTRAINT"})


def extract_schema_columns(texts: list[str]) -> dict[str, set[str]]:
    """Parse CREATE TABLE and ALTER TABLE ... ADD COLUMN DDL statements from backend modules."""
    tables: dict[str, set[str]] = {}
    for text in texts:
        for table, body in CREATE_TABLE_RE.findall(text):
            cols = tables.setdefault(table, set())
            depth = 0
            current: list[str] = []
            for ch in body:
                if ch == "(":
                    depth += 1
                    current.append(ch)
                elif ch == ")":
                    depth -= 1
                    current.append(ch)
                elif ch == "," and depth == 0:
                    item = "".join(current).strip()
                    current = []
                    if item:
                        first = re.split(r"[\s(]+", item)[0].upper()
                        if first not in SQL_KEYWORDS:
                            cols.add(item.split()[0].lower())
                else:
                    current.append(ch)
            item = "".join(current).strip()
            if item:
                first = re.split(r"[\s(]+", item)[0].upper()
                if first not in SQL_KEYWORDS:
                    cols.add(item.split()[0].lower())
        normalized = " ".join(text.replace('"', " ").split())
        for table, col in ALTER_ADD_RE.findall(normalized):
            tables.setdefault(table, set()).add(col.lower())
    return tables


def validate_inventory(schema_cols: dict[str, set[str]], inventory: dict) -> dict:
    """Fail if any DDL column is missing from DATA_CLASSIFICATION.json or misclassified."""
    allowed_classes = set(inventory.get("classes", []))
    tables = inventory.get("tables", {})
    missing: list[str] = []
    invalid: list[str] = []
    total_cols = 0
    for table, cols in sorted(schema_cols.items()):
        entry = tables.get(table)
        if not isinstance(entry, dict):
            missing.append(f"{table}.*")
            continue
        col_map = entry.get("columns", {})
        for col in sorted(cols):
            total_cols += 1
            cls = col_map.get(col)
            if cls is None:
                missing.append(f"{table}.{col}")
            elif cls not in allowed_classes:
                invalid.append(f"{table}.{col}={cls}")
    if missing:
        raise ValueError(f"Unclassified persisted database columns: {missing}")
    if invalid:
        raise ValueError(f"Invalid data classification values: {invalid}")
    return {"tables": len(schema_cols), "columns_classified": total_cols}


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    texts = [(root / rel).read_text(encoding="utf-8") for rel in SCHEMA_SOURCES]
    schema_cols = extract_schema_columns(texts)
    inventory = json.loads((root / "docs/DATA_CLASSIFICATION.json").read_text(encoding="utf-8"))
    summary = validate_inventory(schema_cols, inventory)
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
