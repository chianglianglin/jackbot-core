"""L2: per-day Markdown log of raw conversations. Append-only."""
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path

_BASE_DIR = Path(__file__).resolve().parent.parent.parent
DAILY_DIR = _BASE_DIR / 'data' / 'memory' / 'daily'
TZ = timezone(timedelta(hours=8))  # Asia/Taipei


def append_to_daily_log(entry_text: str, source: str = "discord") -> Path:
    """Append a timestamped entry to today's daily log."""
    DAILY_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(TZ)
    day_path = DAILY_DIR / f"{now.strftime('%Y-%m-%d')}.md"

    header_needed = not day_path.exists()
    with day_path.open("a", encoding="utf-8") as f:
        if header_needed:
            f.write(f"# {now.strftime('%Y-%m-%d')} JackBot log\n\n")
        f.write(f"## {now.strftime('%H:%M:%S')} [{source}]\n\n{entry_text}\n\n")
    return day_path


def append_chunk_and_log(db: sqlite3.Connection, content: str, source: str,
                         source_ref: str = None, importance: float = 0.5) -> int:
    """Write to both SQLite (for retrieval) and daily MD (for cold storage)."""
    cur = db.execute("""
        INSERT INTO chunks (content, source, source_ref, importance)
        VALUES (?, ?, ?, ?)
    """, (content, source, source_ref, importance))
    db.commit()
    append_to_daily_log(content, source=source)
    return cur.lastrowid
