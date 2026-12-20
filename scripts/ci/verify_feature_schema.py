#!/usr/bin/env python3
"""Verify ORM SQLModel tables match idempotent SQL DDL for present R30 features."""

from __future__ import annotations

import importlib
import pkgutil
import re
import sys
from pathlib import Path

from sqlmodel import SQLModel


def main() -> int:
    repo_root = Path(__file__).resolve().parents[2]
    fastapi_dir = repo_root / "servers" / "fastapi"
    sys.path.insert(0, str(fastapi_dir))

    models_dir = fastapi_dir / "models" / "sql"
    sql_dir = fastapi_dir / "alembic" / "sql" / "features"

    present_models = sorted(
        m.name for m in pkgutil.iter_modules([str(models_dir)]) if m.name.startswith("r30_f")
    )
    if not present_models:
        print("SCHEMA_CHECK: foundation branch (0 feature models present) -> OK")
        return 0

    for mod_name in present_models:
        importlib.import_module(f"models.sql.{mod_name}")

    orm_tables = sorted(t for t in SQLModel.metadata.tables if t.startswith("rj_gamma_"))
    ddl_tables: set[str] = set()
    sql_files = sorted(sql_dir.glob("r30_f*_migration.sql")) if sql_dir.is_dir() else []
    for sf in sql_files:
        text = sf.read_text(encoding="utf-8")
        if "CREATE TABLE " in text and "IF NOT EXISTS" not in text:
            print(f"SCHEMA_CHECK FAIL: {sf.name} missing IF NOT EXISTS", file=sys.stderr)
            return 1
        for m in re.finditer(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-zA-Z0-9_]+)", text):
            ddl_tables.add(m.group(1))

    missing_in_ddl = sorted(set(orm_tables) - ddl_tables)
    extra_in_ddl = sorted(ddl_tables - set(orm_tables))
    if missing_in_ddl or extra_in_ddl:
        print(
            f"SCHEMA_CHECK FAIL: missing_in_ddl={missing_in_ddl} extra_in_ddl={extra_in_ddl}",
            file=sys.stderr,
        )
        return 1

    print(
        f"SCHEMA_CHECK PASSED: {len(present_models)} feature module(s), "
        f"{len(orm_tables)}/{len(ddl_tables)} ORM==DDL tables verified"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
