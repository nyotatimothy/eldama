import pathlib
import platform
import re
import os
import sys

import pyodbc

from settings_loader import load_local_settings

load_local_settings()


def _configure_odbc_environment() -> None:
    if platform.system() != "Darwin":
        return

    for odbc_dir in ("/opt/homebrew/etc", "/usr/local/etc"):
        if os.path.isdir(odbc_dir):
            os.environ.setdefault("ODBCSYSINI", odbc_dir)
            break
    os.environ.setdefault("ODBCINSTINI", "odbcinst.ini")


_configure_odbc_environment()

from shared.config import DB_CONNECTION_STRING


def split_batches(sql_text: str):
    # Split on SQL Server batch separator lines containing only GO.
    return [
        chunk.strip()
        for chunk in re.split(r"(?im)^\s*GO\s*$", sql_text)
        if chunk.strip()
    ]


def run_migration(file_path: str):
    sql = pathlib.Path(file_path).read_text(encoding="utf-8")
    batches = split_batches(sql)

    conn = pyodbc.connect(DB_CONNECTION_STRING)
    try:
        cursor = conn.cursor()
        for i, stmt in enumerate(batches, start=1):
            cursor.execute(stmt)
        conn.commit()
        print(f"Migration applied successfully: {file_path} ({len(batches)} batch(es)).")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "migrations/001_ai_project_management_schema.sql"
    run_migration(target)
