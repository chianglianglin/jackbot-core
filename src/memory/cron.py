"""Cron entry point for scheduled jobs.

Usage:
  python -m src.memory.cron build_links           # enqueue to worker queue
  python -m src.memory.cron build_links --now     # run synchronously
  python -m src.memory.cron upgrade_to_core       # enqueue
  python -m src.memory.cron upgrade_to_core --now # run synchronously
"""
import sys
import json
import logging
from .db import open_db
from . import jobs

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()],
)
log = logging.getLogger("cron")


def main():
    if len(sys.argv) < 2:
        print("Usage: python -m src.memory.cron <build_links|upgrade_to_core> [--now]")
        sys.exit(1)

    kind = sys.argv[1]
    now_mode = "--now" in sys.argv

    valid_kinds = {"build_links", "upgrade_to_core", "rebuild_topics", "digest_daily", "detect_contradictions"}
    if kind not in valid_kinds:
        print(f"Unknown kind: {kind}. Valid: {valid_kinds}")
        sys.exit(1)

    if now_mode:
        if kind == "build_links":
            from . import build_links as mod
            result = mod.run(dry_run=False)
        elif kind == "upgrade_to_core":
            from . import upgrade_to_core as mod
            result = mod.run(dry_run=False)
        elif kind == "rebuild_topics":
            from . import topic_tree as mod
            result = mod.rebuild_hot_topics(dry_run=False)
        elif kind == "digest_daily":
            from . import digest as mod
            result = mod.run(dry_run=False)
        elif kind == "detect_contradictions":
            from . import contradiction as mod
            result = mod.run(dry_run=False)
        log.info(f"{kind} result: {json.dumps(result, ensure_ascii=False)}")
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        db = open_db()
        jid = jobs.enqueue(db, kind, {})
        log.info(f"Enqueued {kind} job id={jid}")
        db.close()


if __name__ == "__main__":
    main()
