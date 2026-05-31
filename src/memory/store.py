"""Public API for writing memories.
Hot path is fast: insert + enqueue. Embedding happens in worker."""
import sqlite3
from typing import List, Optional

from . import jobs, chunker, topic_tree
from .daily_log import append_to_daily_log


def write(
    db: sqlite3.Connection,
    content: str,
    source: str,
    source_ref: Optional[str] = None,
    importance: float = 0.5,
) -> List[int]:
    """Split content by source rules, insert each chunk, enqueue embed jobs.
    Returns list of inserted chunk_ids."""
    pieces = chunker.chunk_text(content, source)
    chunk_ids: List[int] = []
    for piece in pieces:
        cur = db.execute(
            """
            INSERT INTO chunks (content, source, source_ref, importance)
            VALUES (?, ?, ?, ?)
            """,
            (piece, source, source_ref, importance),
        )
        chunk_ids.append(cur.lastrowid)
        jobs.enqueue(db, "embed", {"chunk_id": cur.lastrowid})
        try:
            topic_tree.update_hotness(db, piece)
        except Exception:
            pass
    db.commit()
    # L2 cold storage
    append_to_daily_log(content, source=source)
    return chunk_ids
