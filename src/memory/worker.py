"""Worker daemon: polls jobs table, executes jobs.
Run as a separate systemd service from the main bot."""
import sqlite3
import time
import logging
import signal
import sys
from pathlib import Path

from . import jobs as jobs_api
from . import build_links as build_links_mod
from . import upgrade_to_core as upgrade_to_core_mod
from . import topic_tree as topic_tree_mod
from .db import open_db

POLL_INTERVAL = 5  # seconds

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()],  # systemd captures stdout/stderr
)
log = logging.getLogger("worker")

_shutdown = False


def _signal_handler(signum, frame):
    global _shutdown
    log.info(f"Received signal {signum}, shutting down...")
    _shutdown = True


def handle_embed(db: sqlite3.Connection, payload: dict) -> None:
    """Embed a chunk and store its vector. P4 implements the actual embedding."""
    from . import embeddings  # local import to keep startup light
    chunk_id = payload["chunk_id"]
    row = db.execute("SELECT content FROM chunks WHERE id=?", (chunk_id,)).fetchone()
    if not row:
        log.warning(f"chunk {chunk_id} not found, skipping")
        return
    embeddings.embed_and_store(db, chunk_id, row[0])


def handle_build_links(db: sqlite3.Connection, payload: dict) -> None:
    """Run build_links for the window specified in payload."""
    window_minutes = payload.get("window_minutes", 70)
    result = build_links_mod.run(dry_run=False, window_minutes=window_minutes)
    log.info(f"build_links result: {result}")


def handle_upgrade_to_core(db: sqlite3.Connection, payload: dict) -> None:
    result = upgrade_to_core_mod.run(dry_run=False)
    log.info(f"upgrade_to_core result: {result}")


def handle_rebuild_topics(db: sqlite3.Connection, payload: dict) -> None:
    result = topic_tree_mod.rebuild_hot_topics(dry_run=False)
    log.info(f"rebuild_hot_topics result: {result}")


HANDLERS = {
    "embed": handle_embed,
    "build_links": handle_build_links,
    "upgrade_to_core": handle_upgrade_to_core,
    "rebuild_topics": handle_rebuild_topics,
    # M3 adds: digest_daily, detect_contradictions
}


def main():
    signal.signal(signal.SIGTERM, _signal_handler)
    signal.signal(signal.SIGINT, _signal_handler)

    db = open_db()
    n = jobs_api.reset_orphan_jobs(db)
    if n:
        log.info(f"Reset {n} orphaned jobs to pending")

    log.info("Worker started")
    while not _shutdown:
        try:
            job = jobs_api.claim_next(db, kinds=list(HANDLERS.keys()))
            if not job:
                time.sleep(POLL_INTERVAL)
                continue

            log.info(f"Job {job['id']}: kind={job['kind']} attempt={job['attempts']}")
            handler = HANDLERS.get(job["kind"])
            if not handler:
                jobs_api.mark_failed(db, job["id"], f"unknown kind: {job['kind']}", max_attempts=1)
                continue
            try:
                handler(db, job["payload"])
                jobs_api.mark_done(db, job["id"])
            except Exception as e:
                log.exception(f"Job {job['id']} failed")
                jobs_api.mark_failed(db, job["id"], str(e))
        except Exception as e:
            log.exception("Worker loop error")
            time.sleep(POLL_INTERVAL)

    db.close()
    log.info("Worker stopped cleanly")


if __name__ == "__main__":
    main()
