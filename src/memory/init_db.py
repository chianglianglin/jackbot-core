"""Initialize the JackBot v3 memory database.

Creates schema, loads sqlite-vec extension, creates vec_chunks virtual table.
Idempotent — safe to run multiple times.
"""
import sqlite3
import sqlite_vec
import sys
from pathlib import Path

SCHEMA_PATH = Path(__file__).parent / "schema.sql"
EMBEDDING_DIM = 384  # multilingual-e5-small


def init_db(db_path: str) -> None:
    """Initialize v3 schema at db_path. Safe to call repeatedly."""
    db = sqlite3.connect(db_path)
    db.enable_load_extension(True)
    sqlite_vec.load(db)
    db.enable_load_extension(False)

    # Apply main schema
    with open(SCHEMA_PATH) as f:
        db.executescript(f.read())

    # Create vec_chunks virtual table (requires extension loaded)
    db.execute(f"""
        CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(
            chunk_id INTEGER PRIMARY KEY,
            embedding FLOAT[{EMBEDDING_DIM}]
        )
    """)

    db.commit()

    # Smoke test
    vec_version, = db.execute("SELECT vec_version()").fetchone()
    sqlite_version, = db.execute("SELECT sqlite_version()").fetchone()
    print(f"OK | sqlite={sqlite_version} | vec={vec_version}")
    print(f"OK | db_path={db_path}")

    # List tables
    tables = db.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','virtual') ORDER BY name"
    ).fetchall()
    print("Tables:", [t[0] for t in tables])

    db.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python init_db.py <db_path>")
        sys.exit(1)
    init_db(sys.argv[1])
