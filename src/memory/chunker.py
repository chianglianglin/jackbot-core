"""Different sources need different chunking strategies."""
from typing import List

DISCORD_MAX = 1500   # Discord messages are usually short
CLAUDE_MAX = 3000    # Claude Code outputs can be longer, but split for retrieval
WEB_MAX = 2000


def chunk_text(text: str, source: str) -> List[str]:
    text = text.strip()
    if not text:
        return []

    max_len = {
        "discord": DISCORD_MAX,
        "claude_code": CLAUDE_MAX,
        "web_fetch": WEB_MAX,
    }.get(source, 2000)

    if len(text) <= max_len:
        return [text]

    # Simple paragraph-based split, then size-based fallback
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks = []
    buf = ""
    for para in paragraphs:
        if len(buf) + len(para) + 2 <= max_len:
            buf = f"{buf}\n\n{para}" if buf else para
        else:
            if buf:
                chunks.append(buf)
            if len(para) > max_len:
                # paragraph itself too long — hard-split
                for i in range(0, len(para), max_len):
                    chunks.append(para[i:i + max_len])
                buf = ""
            else:
                buf = para
    if buf:
        chunks.append(buf)
    return chunks
