"""P8: Topic Tree — hotness tracking + topic summary generation.

Algorithm:
1. After each chunk is written, extract entity mentions and update topic_hotness
2. Daily cron: for each hot topic (hotness >= HOTNESS_THRESHOLD), rebuild its .md summary
3. Summary has 3 fixed sections: Recent Activity, Decisions, Related Nodes

Uses 'claude -p' for summary generation. No ANTHROPIC_API_KEY needed.
"""
import subprocess
import sqlite3
import re
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

from .db import open_db

log = logging.getLogger("topic_tree")

HOTNESS_THRESHOLD = 5      # topic becomes "hot" after N mentions
_BASE_DIR = Path(__file__).resolve().parent.parent.parent
TOPICS_DIR = _BASE_DIR / 'data' / 'memory' / 'topics'
CLAUDE_TIMEOUT = 90
TZ = timezone(timedelta(hours=8))

# Simple entity extraction: capitalized words, CJK phrases with context
ENTITY_PATTERN = re.compile(
    r'\b([A-Z][a-zA-Z0-9_-]{2,})\b'          # CamelCase / PascalCase names
    r'|`([a-zA-Z][a-zA-Z0-9_.-]{2,})`'        # backtick-quoted identifiers
    r'|([一-鿿]{2,8}(?:專案|系統|服務|模組|框架|資料庫|功能|模型))'  # Chinese project/system names
)

TOPIC_SUMMARY_PROMPT = """\
Generate a concise summary for the topic: {topic}

Recent activity (last 7 days):
{recent_chunks}

Decisions on this topic:
{decisions}

Related topics (via edges):
{related}

Write a markdown summary with exactly these 3 sections:

## 最近活動
(bullet points of what happened with {topic} in the last 7 days, max 5 bullets)

## 決議清單
(list of adopt/reject/defer decisions for {topic})

## 相關節點
(brief list of related topics/entities connected via edges)

Be concise. Each section max 200 characters total. Use Traditional Chinese."""


def extract_entities(content: str) -> list:
    """Extract entity mentions from chunk content."""
    entities = []
    for m in ENTITY_PATTERN.finditer(content):
        entity = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if entity and len(entity) >= 2:
            entities.append(entity.lower())
    return list(set(entities))


def update_hotness(db: sqlite3.Connection, chunk_content: str) -> list:
    """Extract entities from chunk and update topic_hotness. Returns newly hot topics."""
    entities = extract_entities(chunk_content)
    now_ts = int(datetime.now(timezone.utc).timestamp())
    newly_hot = []

    for entity in entities:
        existing = db.execute(
            "SELECT id, hotness, is_hot FROM topic_hotness WHERE topic = ?", (entity,)
        ).fetchone()

        if existing:
            new_hotness = existing[1] + 1
            was_hot = existing[2]
            db.execute("""
                UPDATE topic_hotness
                SET hotness = ?, last_seen = ?,
                    is_hot = CASE WHEN ? >= ? THEN 1 ELSE is_hot END
                WHERE topic = ?
            """, (new_hotness, now_ts, new_hotness, HOTNESS_THRESHOLD, entity))
            if new_hotness >= HOTNESS_THRESHOLD and not was_hot:
                newly_hot.append(entity)
        else:
            is_hot = 1 if 1 >= HOTNESS_THRESHOLD else 0
            db.execute("""
                INSERT INTO topic_hotness (topic, hotness, first_seen, last_seen, is_hot)
                VALUES (?, 1, ?, ?, ?)
            """, (entity, now_ts, now_ts, is_hot))

    db.commit()
    return newly_hot


def get_recent_chunks_for_topic(db: sqlite3.Connection, topic: str, days: int = 7) -> str:
    """Get recent chunks mentioning this topic."""
    cutoff = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    rows = db.execute("""
        SELECT content, source, t_created FROM chunks
        WHERE t_created >= ?
          AND t_invalid_at IS NULL
          AND (lower(content) LIKE lower(?) OR lower(content) LIKE lower(?))
        ORDER BY t_created DESC
        LIMIT 10
    """, (cutoff, f"%{topic}%", f"%{topic.upper()}%")).fetchall()

    if not rows:
        return "(no recent activity)"

    lines = []
    for content, source, ts in rows:
        dt = datetime.fromtimestamp(ts, tz=TZ).strftime("%m/%d")
        lines.append(f"- [{dt} {source}] {content[:150]}")
    return "\n".join(lines[:5])


def get_decisions_for_topic(db: sqlite3.Connection, topic: str) -> str:
    """Get decisions related to this topic."""
    rows = db.execute("""
        SELECT d.verdict, d.rationale, d.t_decided
        FROM decisions d
        JOIN chunks c ON c.id = d.chunk_id
        WHERE lower(d.topic) LIKE lower(?)
          AND c.t_invalid_at IS NULL
        ORDER BY d.t_decided DESC
        LIMIT 10
    """, (f"%{topic}%",)).fetchall()

    if not rows:
        return "(no decisions recorded)"

    lines = []
    for verdict, rationale, ts in rows:
        dt = datetime.fromtimestamp(ts, tz=TZ).strftime("%Y-%m-%d")
        lines.append(f"- [{verdict.upper()}] {rationale or '(no rationale)'} ({dt})")
    return "\n".join(lines)


def get_related_topics(db: sqlite3.Connection, topic: str) -> str:
    """Get related topics via edges."""
    rows = db.execute("""
        SELECT DISTINCT c2.content, e.relation, e.weight
        FROM edges e
        JOIN chunks c1 ON c1.id = e.src_chunk_id
        JOIN chunks c2 ON c2.id = e.dst_chunk_id
        WHERE (lower(c1.content) LIKE lower(?))
          AND c2.t_invalid_at IS NULL
        ORDER BY e.weight DESC
        LIMIT 5
    """, (f"%{topic}%",)).fetchall()

    if not rows:
        return "(no related nodes found)"

    lines = [f"- [{r[1]}] {r[0][:100]}" for r in rows]
    return "\n".join(lines)


def build_topic_summary(db: sqlite3.Connection, topic: str) -> Optional[str]:
    """Generate topic summary using claude -p. Returns markdown string or None on failure."""
    recent = get_recent_chunks_for_topic(db, topic)
    decisions = get_decisions_for_topic(db, topic)
    related = get_related_topics(db, topic)

    prompt = TOPIC_SUMMARY_PROMPT.format(
        topic=topic,
        recent_chunks=recent[:1500],
        decisions=decisions[:500],
        related=related[:500],
    )

    try:
        result = subprocess.run(
            ["claude", "-p", prompt, "--output-format", "text"],
            capture_output=True, text=True, timeout=CLAUDE_TIMEOUT,
        )
        output = result.stdout.strip()
        if not output:
            log.warning(f"Empty Claude response for topic {topic}")
            return None
        return output
    except subprocess.TimeoutExpired:
        log.warning(f"Claude timeout for topic {topic}")
        return None
    except Exception as e:
        log.error(f"Claude call failed for topic {topic}: {e}")
        return None


def write_topic_file(topic: str, summary: str) -> Path:
    """Write/update topic summary to data/memory/topics/<topic>.md"""
    TOPICS_DIR.mkdir(parents=True, exist_ok=True)
    # Sanitize filename
    safe_name = re.sub(r'[^\w\-_]', '_', topic)
    path = TOPICS_DIR / f"{safe_name}.md"

    now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    header = f"# Topic: {topic}\n\n> Last updated: {now}\n\n"
    path.write_text(header + summary, encoding="utf-8")
    return path


def rebuild_hot_topics(dry_run: bool = False) -> dict:
    """Daily cron: rebuild summaries for all hot topics."""
    db = open_db()
    hot_topics = db.execute("""
        SELECT topic, hotness FROM topic_hotness
        WHERE is_hot = 1
        ORDER BY hotness DESC
        LIMIT 20
    """).fetchall()

    log.info(f"rebuild_hot_topics: {len(hot_topics)} hot topics")
    stats = {
        "hot_topics": len(hot_topics),
        "rebuilt": 0,
        "failed": 0,
        "dry_run": dry_run,
    }

    for topic, hotness in hot_topics:
        log.info(f"  [{hotness}] {topic}")
        if dry_run:
            continue

        summary = build_topic_summary(db, topic)
        if summary:
            path = write_topic_file(topic, summary)
            log.info(f"  → written to {path}")
            stats["rebuilt"] += 1
        else:
            stats["failed"] += 1

    db.close()
    return stats


def get_hot_topics_for_injection(db: sqlite3.Connection, query: str, k: int = 3) -> str:
    """Return topic summaries relevant to a query, for !ask context injection."""
    # Find topics mentioned in query
    entities = extract_entities(query)
    if not entities:
        return ""

    relevant_files = []
    for entity in entities[:3]:
        safe_name = re.sub(r'[^\w\-_]', '_', entity)
        path = TOPICS_DIR / f"{safe_name}.md"
        if path.exists():
            content = path.read_text(encoding="utf-8")
            relevant_files.append(content[:500])

    if not relevant_files:
        return ""

    combined = "\n\n---\n\n".join(relevant_files)
    return f"<topic_summaries>\n{combined}\n</topic_summaries>\n\n"


if __name__ == "__main__":
    import sys, json
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    dry = "--dry-run" in sys.argv
    result = rebuild_hot_topics(dry_run=dry)
    print(json.dumps(result, indent=2, ensure_ascii=False))
