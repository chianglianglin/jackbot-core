"""Centralized DB connection helper.
All SQLite connections for JackBot v3 go through here so connection-scoped
pragmas (synchronous, foreign_keys runtime check) are consistently applied
and sqlite-vec extension is loaded.

Note: journal_mode=WAL is persistent (set once in schema.sql, written to
DB header). synchronous is connection-scoped — must be set here every time.
"""
import sqlite3
from pathlib import Path
import sqlite_vec

_BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = str(_BASE_DIR / 'data' / 'memory_v3.db')


def open_db(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection with all v3 conventions applied."""
    db = sqlite3.connect(db_path)
    # Connection-scoped pragmas (must be set per-connection, do not write DB header)
    db.execute("PRAGMA synchronous = NORMAL").fetchone()
    db.execute("PRAGMA foreign_keys = ON").fetchone()
    # Load sqlite-vec extension for vector ops
    db.enable_load_extension(True)
    sqlite_vec.load(db)
    db.enable_load_extension(False)
    return db
