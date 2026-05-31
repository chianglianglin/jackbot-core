"""P6: upgrade_to_core — daily cron to update USER.md with new persistent facts.

Uses 'claude -p' subprocess. No ANTHROPIC_API_KEY needed.

Algorithm:
1. Read yesterday's discord/claude_code chunks
2. Read current USER.md
3. Ask claude -p: what new persistent facts should be added?
4. Backup USER.md → USER.md.bak.YYYY-MM-DD
5. Write updated USER.md
6. Re-sync to SQLite via user_md.sync_user_md_to_sqlite()
"""
import subprocess
import json
import sqlite3
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path

from .db import open_db
from .user_md import USER_MD_PATH, load_user_md, sync_user_md_to_sqlite

log = logging.getLogger("upgrade_to_core")

MAX_CONTENT_CHARS = 4000
_BASE_DIR = Path(__file__).resolve().parent.parent.parent
BACKUP_DIR = _BASE_DIR / 'data' / 'memory'
TZ = timezone(timedelta(hours=8))  # Asia/Taipei
CLAUDE_TIMEOUT = 120

EXTRACTION_PROMPT_TEMPLATE = """\
You are helping maintain a personal knowledge base for a developer.

CURRENT USER.md (existing persistent facts — do NOT duplicate these):
---
{current_user_md}
---

RECENT CONVERSATION CONTENT (raw chunks from Discord and Claude interactions):
---
{recent_content}
---

Task: Extract NEW persistent facts that should be added to USER.md.

STRICT rules:
1. ONLY extract facts DIRECTLY STATED by the user (not Claude's inferences or guesses)
2. ONLY extract PERSISTENT facts (not task-specific details like "user was debugging X today")
3. DO NOT duplicate anything already in USER.md
4. Extract: preferences, tech stack decisions, project names, personal facts, rules

Good examples:
- "我的後端用 FastAPI" → good (tech preference, persistent)
- "我偏好用 PostgreSQL" → good (tech decision, persistent)

Bad examples:
- "昨天修了 bug" → bad (temporary, not persistent)
- "用戶在使用 Python" → bad (inferred, not directly stated)
- Anything already in USER.md → bad (duplicate)

Respond ONLY with a valid JSON object. No markdown, no explanation.
Format:
{{
  "new_facts": [
    {{
      "section": "one of: Identity|Active projects|Communication preferences|Rules|Infrastructure|Other",
      "content": "the fact as a markdown list item starting with -",
      "reason": "one sentence why this is persistent and new"
    }}
  ],
  "summary": "one sentence summary"
}}

If nothing new to add: {{"new_facts": [], "summary": "No new persistent facts found."}}

JSON:"""


def get_recent_chunks(db: sqlite3.Connection, force_today: bool = False) -> str:
    """Get yesterday's chunks (or today's if force_today=True for testing)."""
    now_local = datetime.now(TZ)
    if force_today:
        # For testing: use all chunks ever
        rows = db.execute("""
            SELECT content, source FROM chunks
            WHERE source IN ('discord', 'claude_code')
              AND t_invalid_at IS NULL
            ORDER BY t_created ASC
        """).fetchall()
    else:
        yesterday_start = (now_local - timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0)
        yesterday_end = yesterday_start + timedelta(days=1)
        ts_start = int(yesterday_start.timestamp())
        ts_end = int(yesterday_end.timestamp())
        rows = db.execute("""
            SELECT content, source FROM chunks
            WHERE t_created >= ? AND t_created < ?
              AND source IN ('discord', 'claude_code')
              AND t_invalid_at IS NULL
            ORDER BY t_created ASC
        """, (ts_start, ts_end)).fetchall()

    if not rows:
        return ""

    lines = [f"[{r[1]}] {r[0][:300]}" for r in rows]
    combined = "\n".join(lines)
    if len(combined) > MAX_CONTENT_CHARS:
        combined = combined[:MAX_CONTENT_CHARS] + "\n...(truncated)"
    return combined


def backup_user_md() -> Path:
    """Backup USER.md. Returns backup path."""
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    backup_path = BACKUP_DIR / f"USER.md.bak.{today}"
    if USER_MD_PATH.exists():
        backup_path.write_text(USER_MD_PATH.read_text(encoding="utf-8"), encoding="utf-8")
        log.info(f"USER.md backed up to {backup_path}")
    return backup_path


def apply_new_facts(current_md: str, new_facts: list) -> str:
    """Append new facts to the appropriate sections in USER.md."""
    if not new_facts:
        return current_md

    lines = current_md.splitlines()
    sections = {}
    for i, line in enumerate(lines):
        if line.startswith("## "):
            sections[line[3:].strip()] = i

    result_lines = list(lines)
    from collections import defaultdict
    by_section = defaultdict(list)
    for fact in new_facts:
        by_section[fact["section"]].append(fact["content"])

    for section, facts in by_section.items():
        if section in sections:
            start = sections[section]
            end = len(result_lines)
            for j in range(start + 1, len(result_lines)):
                if result_lines[j].startswith("## "):
                    end = j
                    break
            insert_at = end
            for j in range(end - 1, start, -1):
                if result_lines[j].strip():
                    insert_at = j + 1
                    break
            for fact in reversed(facts):
                result_lines.insert(insert_at, fact)
        else:
            result_lines.append(f"\n## {section}")
            for fact in facts:
                result_lines.append(fact)

    return "\n".join(result_lines)


def run(dry_run: bool = False, force_today: bool = False) -> dict:
    """
    Main entry point.
    dry_run=True: print what would be added, don't write files.
    force_today=True: use today's chunks instead of yesterday's (for testing).
    """
    db = open_db()
    recent_content = get_recent_chunks(db, force_today=force_today)

    if not recent_content:
        log.info("upgrade_to_core: no chunks found, skipping")
        db.close()
        return {"skipped": True, "reason": "no_chunks"}

    current_md = load_user_md()

    prompt = EXTRACTION_PROMPT_TEMPLATE.format(
        current_user_md=current_md[:2000],
        recent_content=recent_content,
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
            log.warning("Empty Claude response")
            db.close()
            return {"error": "empty_response"}

        # Strip markdown fences
        if "```" in raw:
            parts = raw.split("```")
            for part in parts:
                part = part.strip()
                if part.startswith("{") or part.startswith("json\n{"):
                    raw = part.replace("json\n", "", 1)
                    break

        # Find JSON object
        start = raw.find("{")
        end = raw.rfind("}") + 1
        if start >= 0 and end > 0:
            raw = raw[start:end]

        parsed = json.loads(raw)
        new_facts = parsed.get("new_facts", [])
        summary = parsed.get("summary", "")

    except subprocess.TimeoutExpired:
        log.error("Claude timeout in upgrade_to_core")
        db.close()
        return {"error": "timeout"}
    except json.JSONDecodeError as e:
        log.error(f"JSON parse failed: {e}\nRaw: {raw[:200]}")
        db.close()
        return {"error": f"json_parse: {e}"}
    except Exception as e:
        log.error(f"upgrade_to_core failed: {e}")
        db.close()
        return {"error": str(e)}

    log.info(f"upgrade_to_core: {len(new_facts)} new facts. {summary}")
    for f in new_facts:
        log.info(f"  [{f.get('section')}] {f.get('content')} — {f.get('reason','')}")

    if dry_run:
        db.close()
        return {
            "dry_run": True,
            "new_facts_count": len(new_facts),
            "new_facts": new_facts,
            "summary": summary,
        }

    if new_facts:
        backup_user_md()
        new_md = apply_new_facts(current_md, new_facts)
        USER_MD_PATH.write_text(new_md, encoding="utf-8")
        synced = sync_user_md_to_sqlite(db)
        log.info(f"USER.md updated ({len(new_facts)} facts), re-synced {synced} sections")

    db.close()
    return {
        "dry_run": False,
        "new_facts_count": len(new_facts),
        "new_facts": new_facts,
        "summary": summary,
        "user_md_updated": bool(new_facts),
    }


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    dry = "--dry-run" in sys.argv
    force = "--force-today" in sys.argv
    result = run(dry_run=dry, force_today=force)
    print(json.dumps(result, indent=2, ensure_ascii=False))
