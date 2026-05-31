"""Hybrid retrieval: 50% vector + 30% FTS5 + 20% importance.

Score normalization: each component is normalized to [0,1] before weighting,
so absent components don't pull down the final score asymmetrically."""
import sqlite3
import struct
from typing import List, Dict

from . import embeddings

VEC_WEIGHT = 0.50
FTS_WEIGHT = 0.30
IMP_WEIGHT = 0.20

CANDIDATE_K = 50    # how many to pull from each retriever
FINAL_K = 10        # how many to return


def _vec_search(db: sqlite3.Connection, query: str, k: int) -> Dict[int, float]:
    """Returns {chunk_id: vector_similarity_score in [0,1]}."""
    try:
        qvec = embeddings.embed_query(query)
        blob = struct.pack(f"{len(qvec)}f", *qvec)
        rows = db.execute(
            """
            SELECT chunk_id, distance
            FROM vec_chunks
            WHERE embedding MATCH ? AND k = ?
            ORDER BY distance
            """,
            (blob, k),
        ).fetchall()
        if not rows:
            return {}
        # vec0 returns L2 distance — convert to similarity in [0,1].
        # For unit-normalized vectors, L2 distance is in [0, 2].
        return {row[0]: max(0.0, 1.0 - row[1] / 2.0) for row in rows}
    except Exception:
        return {}


def _fts_search(db: sqlite3.Connection, query: str, k: int) -> Dict[int, float]:
    """Run both trigram and ngram FTS, take max score per chunk, normalize."""
    scores: Dict[int, float] = {}
    # FTS5 bm25() returns negative numbers — smaller (more negative) = better match.
    # We invert to positive and normalize.
    for table in ("chunks_fts_trigram", "chunks_fts_ngram"):
        try:
            rows = db.execute(
                f"""
                SELECT rowid, bm25({table}) AS score
                FROM {table}
                WHERE {table} MATCH ?
                ORDER BY score
                LIMIT ?
                """,
                (query, k),
            ).fetchall()
        except sqlite3.OperationalError:
            # Query syntax may not match this tokenizer — skip silently
            continue
        for chunk_id, raw_score in rows:
            sim = 1.0 / (1.0 + abs(raw_score))  # map (-inf, 0] -> (0, 1]
            if chunk_id not in scores or sim > scores[chunk_id]:
                scores[chunk_id] = sim
    return scores


def _importance_scores(db: sqlite3.Connection, chunk_ids: List[int]) -> Dict[int, float]:
    if not chunk_ids:
        return {}
    placeholders = ",".join("?" * len(chunk_ids))
    rows = db.execute(
        f"SELECT id, importance FROM chunks WHERE id IN ({placeholders}) AND (t_invalid_at IS NULL)",
        chunk_ids,
    ).fetchall()
    return {row[0]: row[1] for row in rows}


def search(db: sqlite3.Connection, query: str, k: int = FINAL_K) -> List[dict]:
    """Returns up to k chunks ranked by hybrid score."""
    vec = _vec_search(db, query, CANDIDATE_K)
    fts = _fts_search(db, query, CANDIDATE_K)

    candidates = set(vec.keys()) | set(fts.keys())
    if not candidates:
        return []

    imp = _importance_scores(db, list(candidates))

    final_scores: Dict[int, float] = {}
    for cid in candidates:
        if cid not in imp:
            continue  # filtered out by t_invalid_at
        final_scores[cid] = (
            VEC_WEIGHT * vec.get(cid, 0.0)
            + FTS_WEIGHT * fts.get(cid, 0.0)
            + IMP_WEIGHT * imp[cid]
        )

    top = sorted(final_scores.items(), key=lambda x: x[1], reverse=True)[:k]
    if not top:
        return []

    ids = [t[0] for t in top]
    placeholders = ",".join("?" * len(ids))
    rows = db.execute(
        f"SELECT id, content, source, source_ref, importance, t_created FROM chunks WHERE id IN ({placeholders})",
        ids,
    ).fetchall()
    rows_by_id = {r[0]: r for r in rows}

    return [
        {
            "id": cid,
            "score": score,
            "content": rows_by_id[cid][1],
            "source": rows_by_id[cid][2],
            "source_ref": rows_by_id[cid][3],
            "importance": rows_by_id[cid][4],
            "t_created": rows_by_id[cid][5],
            "components": {
                "vec": vec.get(cid, 0.0),
                "fts": fts.get(cid, 0.0),
                "imp": imp.get(cid, 0.0),
            },
        }
        for cid, score in top
        if cid in rows_by_id
    ]
