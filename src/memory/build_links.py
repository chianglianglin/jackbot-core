"""P5: build_links — hourly cron job to auto-create semantic edges between chunks.

Uses 'claude -p' subprocess (same mechanism as !ask in bot.py).
No ANTHROPIC_API_KEY needed — uses Claude Code CLI session.

Algorithm:
1. Find chunks created in the last WINDOW_MINUTES
2. For each new chunk, retrieve CANDIDATE_K related chunks via hybrid search
3. Ask Claude: which candidates have a semantic relation to the new chunk?
4. Write valid (src, dst, relation, weight) pairs to edges table.

Relations:
  follows      — new chunk is a continuation of old chunk
  refines      — new chunk refines/clarifies/updates old chunk
  contradicts  — new chunk contradicts old chunk
  supports     — new chunk provides evidence for old chunk

Cost control:
  - Max BATCH_SIZE chunks per run (excess deferred to next hour via higher t_created)
  - Skip chunks that already have >= MAX_EDGES_PER_CHUNK outgoing edges
"""
import subprocess
import json
import sqlite3
import logging
import shutil
from datetime import datetime, timezone, timedelta
from typing import Optional

from .db import open_db
from .retrieve import search

log = logging.getLogger("build_links")

BATCH_SIZE = 20          # max new chunks to process per run
CANDIDATE_K = 8          # candidates to retrieve per new chunk
MAX_EDGES_PER_CHUNK = 15 # skip chunks that already have this many edges
WINDOW_MINUTES = 70      # look back this many minutes (slight overlap)
CLAUDE_TIMEOUT = 60      # seconds per Claude call

RELATION_PROMPT_TEMPLATE = """\
You are analyzing semantic relationships between memory chunks.

NEW CHUNK (linking FROM):
ID={new_id} source={new_source}
Content: {new_content}

CANDIDATE CHUNKS (potential targets to link TO):
{candidates}

For each candidate, decide if there is a clear semantic relationship.
Only report relationships where you are CONFIDENT (>= 80% sure).

Valid relations:
- follows: new chunk directly continues or follows up on the candidate
- refines: new chunk refines, clarifies, or updates the candidate
- contradicts: new chunk directly contradicts the candidate
- supports: new chunk provides evidence or support for the candidate

Respond ONLY with a valid JSON array. If no relationships exist, respond with [].
Example: [{{"candidate_id": 2, "relation": "refines", "weight": 0.9}}]

Rules:
- candidate_id is the NUMBER shown in brackets like [1], [2], etc.
- weight must be between 0.8 and 1.0 (only include if >= 0.8)
- Do NOT include candidates with no clear relationship
- Do NOT invent relationships

JSON array:"""


def format_candidates(candidates: list) -> str:
    lines = []
    for i, c in enumerate(candidates, 1):
        lines.append(f"[{i}] ID={c['id']} source={c['source']}")
        lines.append(f"    {c['content'][:200]}")
    return "\n".join(lines)


def call_claude_for_links(new_chunk: dict, candidates: list) -> list:
    """Returns list of {candidate_id, relation, weight} dicts."""
    if not candidates:
        return []

    prompt = RELATION_PROMPT_TEMPLATE.format(
        new_id=new_chunk["id"],
        new_source=new_chunk["source"],
        new_content=new_chunk["content"][:400],
        candidates=format_candidates(candidates),
    )

    try:
        result = subprocess.run(
            ["claude", "-p", prompt, "--output-format", "text"],
            capture_output=True,
            text=True,
            timeout=CLAUDE_TIMEOUT,
        )
        raw = result.stdout.strip()
        if not raw:
            log.warning(f"Empty Claude response for chunk {new_chunk['id']}")
            return []

        # Strip markdown fences if present
        if "```" in raw:
            parts = raw.split("```")
            for part in parts:
                part = part.strip()
                if part.startswith("[") or part.startswith("json\n["):
                    raw = part.replace("json\n", "", 1)
                    break

        # Find JSON array in response
        start = raw.find("[")
        end = raw.rfind("]") + 1
        if start == -1 or end == 0:
            return []
        raw = raw[start:end]

        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            return []
        # Filter to only high-confidence results
        return [r for r in parsed if isinstance(r.get("weight"), (int, float)) and r["weight"] >= 0.8]

    except subprocess.TimeoutExpired:
        log.warning(f"Claude timeout for chunk {new_chunk['id']}")
        return []
    except json.JSONDecodeError as e:
        log.warning(f"JSON parse failed for chunk {new_chunk['id']}: {e}")
        return []
    except Exception as e:
        log.warning(f"Claude call failed for chunk {new_chunk['id']}: {e}")
        return []


def get_new_chunks(db: sqlite3.Connection, window_minutes: int) -> list:
    """Return chunks created in the last window_minutes."""
    cutoff = int((datetime.now(timezone.utc) - timedelta(minutes=window_minutes)).timestamp())
    rows = db.execute("""
        SELECT id, content, source, importance, t_created
        FROM chunks
        WHERE t_created >= ?
          AND t_invalid_at IS NULL
          AND source != 'user_md'
        ORDER BY t_created ASC
        LIMIT ?
    """, (cutoff, BATCH_SIZE)).fetchall()
    return [
        {"id": r[0], "content": r[1], "source": r[2], "importance": r[3], "t_created": r[4]}
        for r in rows
    ]


def already_has_enough_edges(db: sqlite3.Connection, chunk_id: int) -> bool:
    count = db.execute(
        "SELECT COUNT(*) FROM edges WHERE src_chunk_id = ?", (chunk_id,)
    ).fetchone()[0]
    return count >= MAX_EDGES_PER_CHUNK


def write_edges(db: sqlite3.Connection, src_id: int, links: list, candidate_id_map: dict) -> int:
    """Write edges to DB. Returns number of edges written."""
    written = 0
    for link in links:
        pos = link.get("candidate_id")
        dst_id = candidate_id_map.get(pos)
        if not dst_id or dst_id == src_id:
            continue
        relation = link.get("relation", "")
        if relation not in ("follows", "refines", "contradicts", "supports"):
            continue
        weight = float(link.get("weight", 0.8))
        try:
            db.execute("""
                INSERT OR IGNORE INTO edges (src_chunk_id, dst_chunk_id, relation, weight)
                VALUES (?, ?, ?, ?)
            """, (src_id, dst_id, relation, weight))
            written += 1
        except Exception as e:
            log.warning(f"Edge insert failed src={src_id} dst={dst_id}: {e}")
    db.commit()
    return written


def run(dry_run: bool = False, window_minutes: int = WINDOW_MINUTES) -> dict:
    """
    Main entry point. Returns stats dict.
    dry_run=True: print what would happen, don't write to DB.
    """
    db = open_db()
    new_chunks = get_new_chunks(db, window_minutes)
    log.info(f"build_links: found {len(new_chunks)} new chunks in last {window_minutes}min")

    stats = {
        "new_chunks": len(new_chunks),
        "processed": 0,
        "skipped_edges_full": 0,
        "edges_written": 0,
        "dry_run": dry_run,
    }

    for chunk in new_chunks:
        if already_has_enough_edges(db, chunk["id"]):
            stats["skipped_edges_full"] += 1
            continue

        candidates = search(db, chunk["content"][:300], k=CANDIDATE_K)
        candidates = [c for c in candidates if c["id"] != chunk["id"]]

        if not candidates:
            stats["processed"] += 1
            continue

        links = call_claude_for_links(chunk, candidates)

        if dry_run:
            log.info(f"[DRY RUN] chunk {chunk['id']}: would write {len(links)} edges")
            for link in links:
                pos = link.get("candidate_id", 0)
                if 0 < pos <= len(candidates):
                    dst = candidates[pos - 1]
                    log.info(f"  → {link['relation']} (w={link['weight']:.2f}) chunk {dst['id']}: {dst['content'][:60]}")
        else:
            candidate_id_map = {i + 1: c["id"] for i, c in enumerate(candidates)}
            written = write_edges(db, chunk["id"], links, candidate_id_map)
            stats["edges_written"] += written
            log.info(f"chunk {chunk['id']}: {written} edges written")

        stats["processed"] += 1

    db.close()
    log.info(f"build_links done: {stats}")
    return stats


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    dry = "--dry-run" in sys.argv
    window = int(next((sys.argv[i+1] for i, a in enumerate(sys.argv) if a == "--window"), WINDOW_MINUTES))
    result = run(dry_run=dry, window_minutes=window)
    print(json.dumps(result, indent=2, ensure_ascii=False))
