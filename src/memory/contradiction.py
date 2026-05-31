"""P10: detect_contradictions — weekly scan for conflicting facts.

SAFETY FIRST:
- Never automatically sets t_invalid_at
- Only produces a human-readable report
- User must manually run !forget <chunk_id> to invalidate

Algorithm:
1. For each hot topic, retrieve recent chunks (last 30 days)
2. Use vector similarity to find candidate pairs (cosine > 0.7)
3. For each high-similarity pair, ask claude -p: do these contradict?
4. Write confirmed contradictions to contradiction report

Uses 'claude -p' subprocess.
"""
import subprocess
import struct
import sqlite3
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

import sqlite_vec

from .db import open_db

log = logging.getLogger("contradiction")

_BASE_DIR = Path(__file__).resolve().parent.parent.parent
REPORTS_DIR = _BASE_DIR / 'data' / 'memory'
CLAUDE_TIMEOUT = 60
TZ = timezone(timedelta(hours=8))
HOTNESS_THRESHOLD = 5
MAX_CHUNK_PAIRS = 50
VECTOR_SIMILARITY_THRESHOLD = 0.75  # only check pairs that are semantically close

CONTRADICTION_PROMPT = """\
Compare these two memory chunks and determine if they contradict each other.

Chunk A (ID={id_a}):
{content_a}

Chunk B (ID={id_b}):
{content_b}

Do these chunks contradict each other? A contradiction means they make conflicting claims about the same fact.

Answer with EXACTLY one of:
- YES: <brief explanation of the contradiction>
- NO: <brief reason they don't contradict>

Do not add any other text."""


def get_hot_topics(db: sqlite3.Connection) -> list:
    """Return list of hot topic names."""
    rows = db.execute("""
        SELECT topic FROM topic_hotness
        WHERE is_hot = 1
        ORDER BY hotness DESC
        LIMIT 20
    """).fetchall()
    return [r[0] for r in rows]


def get_recent_chunks_for_topic(db: sqlite3.Connection, topic: str, days: int = 30) -> list:
    """Get recent chunks mentioning topic, with their embeddings."""
    cutoff = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    rows = db.execute("""
        SELECT c.id, c.content
        FROM chunks c
        WHERE c.t_created >= ?
          AND c.t_invalid_at IS NULL
          AND (lower(c.content) LIKE lower(?) OR lower(c.content) LIKE lower(?))
        ORDER BY c.t_created DESC
        LIMIT 20
    """, (cutoff, f"%{topic}%", f"%{topic.upper()}%")).fetchall()
    return [{"id": r[0], "content": r[1]} for r in rows]


def get_embedding(db: sqlite3.Connection, chunk_id: int) -> Optional[list]:
    """Get stored embedding for a chunk."""
    row = db.execute(
        "SELECT embedding FROM vec_chunks WHERE chunk_id = ?", (chunk_id,)
    ).fetchone()
    if not row or not row[0]:
        return None
    blob = row[0]
    n = len(blob) // 4
    return list(struct.unpack(f"{n}f", blob))


def cosine_similarity(a: list, b: list) -> float:
    """Compute cosine similarity between two vectors."""
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(x * x for x in b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def check_contradiction(chunk_a: dict, chunk_b: dict) -> Optional[str]:
    """Ask claude -p if two chunks contradict. Returns explanation or None."""
    prompt = CONTRADICTION_PROMPT.format(
        id_a=chunk_a["id"],
        content_a=chunk_a["content"][:400],
        id_b=chunk_b["id"],
        content_b=chunk_b["content"][:400],
    )

    try:
        result = subprocess.run(
            ["claude", "-p", prompt, "--output-format", "text"],
            capture_output=True, text=True, timeout=CLAUDE_TIMEOUT,
        )
        output = result.stdout.strip()
        if output.upper().startswith("YES:"):
            return output[4:].strip()
        return None
    except Exception as e:
        log.warning(f"Claude call failed: {e}")
        return None


def run(dry_run: bool = False) -> dict:
    """
    Main entry point. Always produces a report, never writes to DB.
    dry_run=True: only print what pairs would be checked, don't call Claude.
    """
    db = open_db()
    db.enable_load_extension(True)
    sqlite_vec.load(db)
    db.enable_load_extension(False)

    hot_topics = get_hot_topics(db)
    log.info(f"detect_contradictions: scanning {len(hot_topics)} hot topics")

    contradictions = []
    pairs_checked = 0

    for topic in hot_topics:
        if pairs_checked >= MAX_CHUNK_PAIRS:
            break

        chunks = get_recent_chunks_for_topic(db, topic)
        if len(chunks) < 2:
            continue

        # Get embeddings for all chunks in this topic
        chunks_with_emb = []
        for chunk in chunks:
            emb = get_embedding(db, chunk["id"])
            if emb:
                chunks_with_emb.append({**chunk, "embedding": emb})

        # Find high-similarity pairs
        for i in range(len(chunks_with_emb)):
            for j in range(i + 1, len(chunks_with_emb)):
                if pairs_checked >= MAX_CHUNK_PAIRS:
                    break

                a = chunks_with_emb[i]
                b = chunks_with_emb[j]
                sim = cosine_similarity(a["embedding"], b["embedding"])

                if sim < VECTOR_SIMILARITY_THRESHOLD:
                    continue  # not similar enough to be a contradiction

                pairs_checked += 1
                log.info(f"  Checking pair ({a['id']}, {b['id']}) sim={sim:.3f}")

                if dry_run:
                    log.info(f"  [DRY RUN] would check: {a['content'][:60]} vs {b['content'][:60]}")
                    continue

                explanation = check_contradiction(a, b)
                if explanation:
                    contradictions.append({
                        "topic": topic,
                        "chunk_a_id": a["id"],
                        "chunk_a": a["content"][:200],
                        "chunk_b_id": b["id"],
                        "chunk_b": b["content"][:200],
                        "similarity": sim,
                        "explanation": explanation,
                    })
                    log.info(f"  ⚠️ Contradiction found: {explanation[:80]}")

    db.close()

    # Write report
    if not dry_run:
        today = datetime.now(TZ).strftime("%Y-%m-%d")
        report_path = REPORTS_DIR / f"contradiction_report_{today}.md"
        _write_report(report_path, contradictions, pairs_checked)
        log.info(f"Report written: {report_path}")
    else:
        report_path = None

    return {
        "dry_run": dry_run,
        "hot_topics_scanned": len(hot_topics),
        "pairs_checked": pairs_checked,
        "contradictions_found": len(contradictions),
        "report_path": str(report_path) if report_path else None,
        "contradictions": contradictions,
    }


def _write_report(path: Path, contradictions: list, pairs_checked: int) -> None:
    """Write contradiction report to markdown file."""
    now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    lines = [
        f"# Contradiction Report: {now}",
        f"\n> Scanned {pairs_checked} chunk pairs. Found {len(contradictions)} contradictions.",
        "\n⚠️ **這是參考報告。系統不會自動修改任何資料。**",
        "如要標記某個事實為失效，請用 `!forget <chunk_id>` 手動操作。\n",
    ]

    if not contradictions:
        lines.append("\n✅ 沒有偵測到矛盾。\n")
    else:
        lines.append(f"\n## 偵測到 {len(contradictions)} 個可能的矛盾\n")
        for i, c in enumerate(contradictions, 1):
            lines.extend([
                f"### {i}. Topic: {c['topic']} (相似度: {c['similarity']:.3f})",
                f"\n**Chunk A** (ID: {c['chunk_a_id']})",
                f"```\n{c['chunk_a']}\n```",
                f"\n**Chunk B** (ID: {c['chunk_b_id']})",
                f"```\n{c['chunk_b']}\n```",
                f"\n**矛盾說明**: {c['explanation']}",
                f"\n**處理建議**: 如果 Chunk A 是舊事實,執行 `!forget {c['chunk_a_id']}`",
                f"如果 Chunk B 是舊事實,執行 `!forget {c['chunk_b_id']}`\n",
                "---\n",
            ])

    path.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    import sys, json
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    dry = "--dry-run" in sys.argv
    result = run(dry_run=dry)
    print(json.dumps(result, indent=2, ensure_ascii=False))
