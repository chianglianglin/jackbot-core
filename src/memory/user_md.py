"""USER.md is the source of truth for L0 persistent memory.
SQLite mirrors it for retrieval. This module keeps them in sync.
"""
import sqlite3
from pathlib import Path

_BASE_DIR = Path(__file__).resolve().parent.parent.parent
USER_MD_PATH = _BASE_DIR / 'data' / 'memory' / 'USER.md'


def load_user_md() -> str:
    """Read the full USER.md content."""
    if not USER_MD_PATH.exists():
        return ""
    return USER_MD_PATH.read_text(encoding="utf-8")


def sync_user_md_to_sqlite(db: sqlite3.Connection) -> int:
    """Replace any existing source='user_md' chunks with current USER.md sections.
    Each H2 section becomes one chunk. Returns number of chunks written."""
    content = load_user_md()
    if not content:
        return 0

    # Parse H2 sections
    sections = []
    current_title = None
    current_lines = []
    for line in content.splitlines():
        if line.startswith("## "):
            if current_title:
                sections.append((current_title, "\n".join(current_lines).strip()))
            current_title = line[3:].strip()
            current_lines = []
        elif current_title:
            current_lines.append(line)
    if current_title:
        sections.append((current_title, "\n".join(current_lines).strip()))

    # Atomic replace
    db.execute("DELETE FROM chunks WHERE source = 'user_md'")
    written = 0
    for title, body in sections:
        if not body:
            continue
        chunk = f"# {title}\n{body}"
        db.execute("""
            INSERT INTO chunks (content, source, source_ref, importance)
            VALUES (?, 'user_md', ?, 1.0)
        """, (chunk, f"USER.md#{title}"))
        written += 1
    db.commit()
    return written


def build_context_preamble() -> str:
    """Return the USER.md content formatted for prompt injection.
    Called on every Discord interaction."""
    content = load_user_md()
    if not content:
        return ""
    return f"<user_md>\n{content}\n</user_md>\n\n"


if __name__ == "__main__":
    from .db import open_db
    db = open_db()
    n = sync_user_md_to_sqlite(db)
    print(f"Synced {n} sections from USER.md")
