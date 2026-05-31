"""Durable job queue backed by SQLite jobs table."""
import sqlite3
import json
import time
from typing import Optional


def enqueue(db: sqlite3.Connection, kind: str, payload: Optional[dict] = None) -> int:
    cur = db.execute("""
        INSERT INTO jobs (kind, payload, status) VALUES (?, ?, 'pending')
    """, (kind, json.dumps(payload or {}, ensure_ascii=False)))
    db.commit()
    return cur.lastrowid


def claim_next(db: sqlite3.Connection, kinds: Optional[list] = None) -> Optional[dict]:
    """Atomically claim the next pending job."""
    if kinds:
        placeholders = ",".join("?" * len(kinds))
        query = f"""
            UPDATE jobs SET status='running', t_started=strftime('%s','now'), attempts=attempts+1
            WHERE id = (
                SELECT id FROM jobs
                WHERE status='pending' AND kind IN ({placeholders})
                ORDER BY t_created LIMIT 1
            )
            RETURNING id, kind, payload, attempts
        """
        row = db.execute(query, kinds).fetchone()
    else:
        row = db.execute("""
            UPDATE jobs SET status='running', t_started=strftime('%s','now'), attempts=attempts+1
            WHERE id = (
                SELECT id FROM jobs WHERE status='pending'
                ORDER BY t_created LIMIT 1
            )
            RETURNING id, kind, payload, attempts
        """).fetchone()
    db.commit()
    if not row:
        return None
    return {"id": row[0], "kind": row[1], "payload": json.loads(row[2] or "{}"), "attempts": row[3]}


def mark_done(db: sqlite3.Connection, job_id: int) -> None:
    db.execute("""
        UPDATE jobs SET status='done', t_finished=strftime('%s','now')
        WHERE id=?
    """, (job_id,))
    db.commit()


def mark_failed(db: sqlite3.Connection, job_id: int, error: str, max_attempts: int = 3) -> None:
    row = db.execute("SELECT attempts FROM jobs WHERE id=?", (job_id,)).fetchone()
    attempts = row[0] if row else 0
    new_status = 'failed' if attempts >= max_attempts else 'pending'
    db.execute("""
        UPDATE jobs SET status=?, last_error=?, t_finished=strftime('%s','now')
        WHERE id=?
    """, (new_status, error[:2000], job_id))
    db.commit()


def reset_orphan_jobs(db: sqlite3.Connection, stale_seconds: int = 600) -> int:
    """On daemon startup, reset jobs marked 'running' that have been stuck > stale_seconds."""
    cutoff = int(time.time()) - stale_seconds
    cur = db.execute("""
        UPDATE jobs SET status='pending', t_started=NULL
        WHERE status='running' AND t_started < ?
    """, (cutoff,))
    db.commit()
    return cur.rowcount
