"""P9: digest_daily — daily/weekly summary generation.

Reads yesterday's chunks + decisions → claude -p → daily digest markdown.
Weekly digest on Sundays. Uses 'claude -p' subprocess.
"""
import subprocess
import sqlite3
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path

from .db import open_db

log = logging.getLogger("digest")

_BASE_DIR = Path(__file__).resolve().parent.parent.parent
DAILY_DIR = _BASE_DIR / 'data' / 'memory' / 'daily'
CLAUDE_TIMEOUT = 120
TZ = timezone(timedelta(hours=8))
MAX_CONTENT_CHARS = 4000

DAILY_DIGEST_PROMPT = """\
Generate a concise daily digest for {date}.

Chunks from yesterday:
{chunks_text}

Decisions made yesterday:
{decisions_text}

Write a digest in Traditional Chinese with exactly these 3 sections:

## 昨天做了什麼
(2-4 bullet points of main activities)

## 處理過的專案
(list of projects/topics that came up)

## 重要決定
(any decisions recorded, or "無" if none)

Keep each section brief. Total length under 500 characters."""

WEEKLY_DIGEST_PROMPT = """\
Generate a weekly summary for the week of {week_label}.

Daily digests from this week:
{daily_digests}

Write a weekly summary in Traditional Chinese:

## 本週重點
(3-5 bullet points of main themes)

## 重要決議
(key decisions from the week)

## 下週待關注
(anything that might need attention next week)

Keep it concise. Total under 600 characters."""


def get_chunks_for_date(db: sqlite3.Connection, date_str: str) -> str:
    """Get chunks from a specific date (YYYY-MM-DD in Asia/Taipei)."""
    local_date = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=TZ)
    ts_start = int(local_date.timestamp())
    ts_end = int((local_date + timedelta(days=1)).timestamp())

    rows = db.execute("""
        SELECT content, source FROM chunks
        WHERE t_created >= ? AND t_created < ?
          AND t_invalid_at IS NULL
          AND source != 'user_md'
        ORDER BY t_created ASC
    """, (ts_start, ts_end)).fetchall()

    if not rows:
        return "(no activity)"

    lines = [f"[{r[1]}] {r[0][:200]}" for r in rows]
    combined = "\n".join(lines)
    return combined[:MAX_CONTENT_CHARS]


def get_decisions_for_date(db: sqlite3.Connection, date_str: str) -> str:
    """Get decisions from a specific date."""
    local_date = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=TZ)
    ts_start = int(local_date.timestamp())
    ts_end = int((local_date + timedelta(days=1)).timestamp())

    rows = db.execute("""
        SELECT d.topic, d.verdict, d.rationale
        FROM decisions d
        WHERE d.t_decided >= ? AND d.t_decided < ?
        ORDER BY d.t_decided ASC
    """, (ts_start, ts_end)).fetchall()

    if not rows:
        return "無"

    lines = [f"- [{r[1].upper()}] {r[0]}: {r[2] or ''}" for r in rows]
    return "\n".join(lines)


def call_claude(prompt: str) -> str:
    """Call claude -p and return output."""
    try:
        result = subprocess.run(
            ["claude", "-p", prompt, "--output-format", "text"],
            capture_output=True, text=True, timeout=CLAUDE_TIMEOUT,
        )
        return result.stdout.strip() or ""
    except subprocess.TimeoutExpired:
        log.warning("Claude timeout in digest")
        return ""
    except Exception as e:
        log.error(f"Claude call failed: {e}")
        return ""


def generate_daily_digest(date_str: str, force: bool = False, dry_run: bool = False) -> dict:
    """Generate daily digest for date_str (YYYY-MM-DD)."""
    DAILY_DIR.mkdir(parents=True, exist_ok=True)
    output_path = DAILY_DIR / f"{date_str}-digest.md"

    if output_path.exists() and not force:
        log.info(f"Daily digest already exists: {output_path}")
        return {"skipped": True, "path": str(output_path)}

    db = open_db()
    chunks_text = get_chunks_for_date(db, date_str)
    decisions_text = get_decisions_for_date(db, date_str)
    db.close()

    if chunks_text == "(no activity)" and decisions_text == "無":
        log.info(f"No content for {date_str}, skipping")
        return {"skipped": True, "reason": "no_content"}

    log.info(f"Generating daily digest for {date_str}")
    prompt = DAILY_DIGEST_PROMPT.format(
        date=date_str,
        chunks_text=chunks_text,
        decisions_text=decisions_text,
    )

    if dry_run:
        log.info(f"[DRY RUN] would generate digest for {date_str}")
        log.info(f"  chunks: {len(chunks_text)} chars")
        log.info(f"  decisions: {decisions_text[:100]}")
        return {"dry_run": True, "date": date_str}

    summary = call_claude(prompt)
    if not summary:
        return {"error": "empty_response", "date": date_str}

    now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    content = f"# Daily Digest: {date_str}\n\n> Generated: {now}\n\n{summary}\n"
    output_path.write_text(content, encoding="utf-8")
    log.info(f"Daily digest written: {output_path}")

    return {"date": date_str, "path": str(output_path), "chars": len(content)}


def generate_weekly_digest(week_label: str, daily_dates: list, dry_run: bool = False) -> dict:
    """Generate weekly digest from a list of daily digest dates."""
    DAILY_DIR.mkdir(parents=True, exist_ok=True)
    output_path = DAILY_DIR / f"{week_label}-digest.md"

    daily_texts = []
    for date_str in daily_dates:
        daily_path = DAILY_DIR / f"{date_str}-digest.md"
        if daily_path.exists():
            daily_texts.append(f"### {date_str}\n{daily_path.read_text(encoding='utf-8')[:600]}")

    if not daily_texts:
        return {"skipped": True, "reason": "no_daily_digests"}

    prompt = WEEKLY_DIGEST_PROMPT.format(
        week_label=week_label,
        daily_digests="\n\n".join(daily_texts)[:5000],
    )

    if dry_run:
        log.info(f"[DRY RUN] would generate weekly digest for {week_label}")
        return {"dry_run": True, "week": week_label}

    summary = call_claude(prompt)
    if not summary:
        return {"error": "empty_response", "week": week_label}

    now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    content = f"# Weekly Digest: {week_label}\n\n> Generated: {now}\n\n{summary}\n"
    output_path.write_text(content, encoding="utf-8")
    log.info(f"Weekly digest written: {output_path}")

    return {"week": week_label, "path": str(output_path)}


def run(dry_run: bool = False) -> dict:
    """Main entry point. Called daily by cron."""
    now_local = datetime.now(TZ)
    yesterday = (now_local - timedelta(days=1)).strftime("%Y-%m-%d")

    result = {"daily": None, "weekly": None}
    result["daily"] = generate_daily_digest(yesterday, dry_run=dry_run)

    # Generate weekly digest on Sundays (weekday 6)
    if now_local.weekday() == 6:
        week_label = now_local.strftime("%Y-W%V")
        # Collect last 7 days
        daily_dates = [
            (now_local - timedelta(days=i)).strftime("%Y-%m-%d")
            for i in range(1, 8)
        ]
        result["weekly"] = generate_weekly_digest(week_label, daily_dates, dry_run=dry_run)

    return result


if __name__ == "__main__":
    import sys, json
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    dry = "--dry-run" in sys.argv
    result = run(dry_run=dry)
    print(json.dumps(result, indent=2, ensure_ascii=False))
