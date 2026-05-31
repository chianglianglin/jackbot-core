"""P7: Decision management helpers for !decide, !reject, !design_diff.

Decisions are high-importance chunks (importance=1.0) linked to decisions table.
Uses 'claude -p' for design_diff generation. No ANTHROPIC_API_KEY needed.
"""
import subprocess
import sqlite3
import logging
from typing import Optional
from datetime import datetime, timezone, timedelta

from .store import write as store_write

log = logging.getLogger("decide")
TZ = timezone(timedelta(hours=8))
CLAUDE_TIMEOUT = 90

DESIGN_DIFF_PROMPT_TEMPLATE = """\
Generate a design decision changelog for topic: {topic}

Recent decisions (newest first):
{decisions_text}

Create a markdown table with 3 columns: Added, Removed, Kept.
Format:
| Added | Removed | Kept |
|-------|---------|------|
| new things adopted | things rejected/deprecated | things unchanged |

After the table, add one line:
**Current stance on {topic}:** (one sentence summary)

Be specific and concise. Use actual content from the decisions above."""


def record_decision(
    db: sqlite3.Connection,
    topic: str,
    verdict: str,
    content: str,
    source_ref: Optional[str] = None,
) -> dict:
    """Record a decision. Creates a chunk with importance=1.0, links to decisions table."""
    full_content = f"[DECISION] topic={topic} verdict={verdict}\n{content}"
    chunk_ids = store_write(
        db,
        content=full_content,
        source="discord",
        source_ref=source_ref,
        importance=1.0,
    )
    chunk_id = chunk_ids[0]

    cur = db.execute("""
        INSERT INTO decisions (chunk_id, topic, verdict, rationale)
        VALUES (?, ?, ?, ?)
    """, (chunk_id, topic.lower().strip(), verdict, content))
    db.commit()

    return {"chunk_id": chunk_id, "decision_id": cur.lastrowid}


def get_decisions_for_topic(db: sqlite3.Connection, topic: str, limit: int = 20) -> list:
    """Retrieve all decisions for a topic, newest first."""
    rows = db.execute("""
        SELECT d.id, d.topic, d.verdict, d.rationale, d.t_decided
        FROM decisions d
        JOIN chunks c ON c.id = d.chunk_id
        WHERE lower(d.topic) LIKE lower(?)
          AND c.t_invalid_at IS NULL
        ORDER BY d.t_decided DESC
        LIMIT ?
    """, (f"%{topic.lower()}%", limit)).fetchall()

    return [
        {"id": r[0], "topic": r[1], "verdict": r[2], "rationale": r[3], "t_decided": r[4]}
        for r in rows
    ]


def generate_design_diff(topic: str, decisions: list) -> str:
    """Use claude -p to generate Added/Removed/Kept diff table."""
    if not decisions:
        return f"找不到 topic `{topic}` 的任何決議。先用 `!decide` 記錄一些吧。"

    decisions_text = "\n".join(
        f"- [{d['verdict'].upper()}] {d['rationale'] or '(no rationale)'}  "
        f"(t={datetime.fromtimestamp(d['t_decided'], tz=TZ).strftime('%Y-%m-%d')})"
        for d in decisions[:15]
    )

    prompt = DESIGN_DIFF_PROMPT_TEMPLATE.format(
        topic=topic,
        decisions_text=decisions_text,
    )

    try:
        result = subprocess.run(
            ["claude", "-p", prompt, "--output-format", "text"],
            capture_output=True,
            text=True,
            timeout=CLAUDE_TIMEOUT,
        )
        output = result.stdout.strip()
        if not output:
            return "⚠️ Claude 沒有回傳內容"
        return output
    except subprocess.TimeoutExpired:
        return "⚠️ Claude 超時,請稍後再試"
    except Exception as e:
        log.error(f"design_diff failed: {e}")
        return f"⚠️ 錯誤: {e}"
