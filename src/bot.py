import os
import discord
from discord.ext import commands
from dotenv import load_dotenv
import logging

from memory.db import open_db
from memory import store, retrieve, user_md

load_dotenv()
logger = logging.getLogger(__name__)

# Long-lived SQLite connection. WAL mode + connection-scoped pragmas applied by open_db().
db = open_db()

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix='!', intents=intents, help_command=None)
OWNER_ID = int(os.getenv('DISCORD_OWNER_ID', '0'))

def is_owner():
    async def predicate(ctx):
        return ctx.author.id == OWNER_ID
    return commands.check(predicate)

@bot.event
async def on_ready():
    logger.info(f'JackBot 已上線: {bot.user}')
    n = user_md.sync_user_md_to_sqlite(db)
    logger.info(f'USER.md synced: {n} sections')
    channel_id = int(os.getenv('DISCORD_CHANNEL_ID', '0'))
    if channel_id:
        channel = bot.get_channel(channel_id)
        if channel:
            await channel.send("🤖 JackBot 已上線！輸入 `!help` 查看指令。")

@bot.command(name='help')
@is_owner()
async def help_cmd(ctx):
    help_text = """
🤖 **JackBot Core 指令列表**

`!ask <問題>` - 問 Claude 任何問題（自動注入 USER.md + 相關記憶）
`!remember <內容>` - 主動記住一段話（importance=0.8）
`!memory <關鍵字>` - 查記憶但不問 Claude（debug 用）
`!forget <chunk_id>` - 標記某條記憶失效（soft delete）
`!decide <topic> <adopt|reject|defer> [rationale]` - 記錄明確決議
`!reject <topic> [reason]` - 快速記錄拒絕決議
`!design_diff <topic>` - 查看 topic 的決議變更歷史
`!email <主旨> | <內容>` - 寄信到你的 Gmail
`!status` - 查看 JackBot 狀態
`!help` - 顯示此說明
"""
    await ctx.send(help_text)

@bot.command(name='ask')
@is_owner()
async def ask_cmd(ctx, *, prompt: str):
    from claude_runner import run_claude
    msg = await ctx.send("⏳ Claude Code 處理中...")

    from memory.topic_tree import get_hot_topics_for_injection
    preamble = user_md.build_context_preamble()
    topics_block = get_hot_topics_for_injection(db, prompt)
    hits = retrieve.search(db, prompt, k=5)
    memory_block = ""
    if hits:
        lines = [f"- [{h['source']}] {h['content']}" for h in hits]
        memory_block = "<memory>\n" + "\n".join(lines) + "\n</memory>\n\n"
    enriched = f"{preamble}{topics_block}{memory_block}<question>\n{prompt}\n</question>"

    result = await run_claude(enriched)

    store.write(db, result, source='claude_code',
                source_ref=f"discord:{ctx.message.id}", importance=0.5)

    if len(result) > 1900:
        for i in range(0, len(result), 1900):
            await ctx.send(result[i:i+1900])
        await msg.delete()
    else:
        await msg.edit(content=result)

@bot.command(name='email')
@is_owner()
async def email_cmd(ctx, *, args: str):
    from gmail_sender import send_email
    parts = args.split('|', 1)
    if len(parts) != 2:
        await ctx.send("❌ 格式：`!email 主旨 | 內容`")
        return
    subject, body = parts[0].strip(), parts[1].strip()
    gmail_to = os.getenv('NOTIFICATION_EMAIL', '')
    success = send_email(gmail_to, subject, body)
    if success:
        await ctx.send(f"✅ 信件已寄送到 {gmail_to}")
    else:
        await ctx.send("❌ 寄信失敗，請查看 log")

@bot.command(name='remember')
@is_owner()
async def remember_cmd(ctx, *, content: str):
    ids = store.write(db, content, source='discord',
                      source_ref=f"discord:{ctx.message.id}", importance=0.8)
    await ctx.send(f"✅ 已記住({len(ids)} chunks, id={ids})")

@bot.command(name='memory')
@is_owner()
async def memory_cmd(ctx, *, query: str):
    hits = retrieve.search(db, query, k=10)
    if not hits:
        await ctx.send("(無結果)")
        return
    lines = [f"`{h['id']}` **{h['score']:.2f}** [{h['source']}] {h['content'][:80]}" for h in hits]
    out = "\n".join(lines)
    await ctx.send(out[:1900])

@bot.command(name='forget')
@is_owner()
async def forget_cmd(ctx, chunk_id: int):
    cur = db.execute(
        "UPDATE chunks SET t_invalid_at = strftime('%s','now') WHERE id=? AND t_invalid_at IS NULL",
        (chunk_id,))
    db.commit()
    if cur.rowcount:
        await ctx.send(f"✅ chunk {chunk_id} 已標記失效")
    else:
        await ctx.send(f"❌ chunk {chunk_id} 不存在或已失效")


@bot.command(name='decide')
@is_owner()
async def decide_cmd(ctx, topic: str, verdict: str, *, rationale: str = ""):
    """Usage: !decide <topic> <adopt|reject|defer> [rationale]"""
    from memory.decide import record_decision
    valid_verdicts = ("adopt", "reject", "defer")
    if verdict not in valid_verdicts:
        await ctx.send(f"❌ verdict 必須是 {valid_verdicts} 之一")
        return
    content = rationale or f"{verdict} on {topic}"
    result = record_decision(
        db, topic=topic, verdict=verdict, content=content,
        source_ref=f"discord:{ctx.message.id}"
    )
    await ctx.send(
        f"✅ 決議已記錄\n"
        f"topic=`{topic}` verdict=`{verdict}`\n"
        f"chunk_id={result['chunk_id']} decision_id={result['decision_id']}"
    )


@bot.command(name='reject')
@is_owner()
async def reject_cmd(ctx, topic: str, *, reason: str = ""):
    """Usage: !reject <topic> [reason]"""
    from memory.decide import record_decision
    content = reason or f"rejected {topic}"
    result = record_decision(
        db, topic=topic, verdict="reject", content=content,
        source_ref=f"discord:{ctx.message.id}"
    )
    await ctx.send(f"✅ 拒絕決議已記錄: topic=`{topic}` chunk_id={result['chunk_id']}")


@bot.command(name='design_diff')
@is_owner()
async def design_diff_cmd(ctx, *, topic: str):
    """Usage: !design_diff <topic>"""
    from memory.decide import get_decisions_for_topic, generate_design_diff
    msg = await ctx.send(f"⏳ 分析 `{topic}` 的決議歷史...")
    decisions = get_decisions_for_topic(db, topic)
    diff_text = generate_design_diff(topic, decisions)
    output = f"**`{topic}` 決議 diff**\n\n{diff_text}"
    if len(output) > 1900:
        output = output[:1900] + "..."
    await msg.edit(content=output)


@bot.command(name='status')
@is_owner()
async def status_cmd(ctx):
    import platform
    await ctx.send(
        f"✅ **JackBot 狀態**\n"
        f"🖥️ 系統：{platform.system()} {platform.release()}\n"
        f"🐍 Python：{platform.python_version()}\n"
        f"🤖 Discord.py：{discord.__version__}\n"
        f"📡 延遲：{round(bot.latency * 1000)}ms"
    )

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CheckFailure):
        await ctx.send("❌ 你沒有權限使用此指令")
    else:
        logger.error(f"指令錯誤: {error}")
