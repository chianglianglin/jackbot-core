<div align="center">

# 🤖 JackBot Core

**A Discord bot with persistent memory, powered by hybrid vector + full-text retrieval and automatic knowledge graph evolution**

[![Python](https://img.shields.io/badge/Python-3.12+-blue?style=flat-square&logo=python)](https://python.org)
[![Discord.py](https://img.shields.io/badge/discord.py-2.x-5865F2?style=flat-square&logo=discord)](https://discordpy.readthedocs.io)
[![SQLite](https://img.shields.io/badge/SQLite-WAL_Mode-003B57?style=flat-square&logo=sqlite)](https://sqlite.org)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)

</div>

---

## ✨ Features

### 🧠 Persistent Memory System (M1/M2/M3)
- **Hybrid Retrieval**: 50% vector search + 30% FTS5 full-text + 20% importance scoring
- **Auto Evolution**: Automatically builds knowledge graph, detects contradictions, generates daily digests
- **Multilingual**: Supports Traditional Chinese + English via MiniLM-384 embeddings
- **Self-updating**: Extracts core facts and updates user profile (USER.md) automatically

### 💬 Discord Commands
| Command | Description |
|---------|-------------|
| `!ask <question>` | Query the memory system with hybrid retrieval |
| `!remember <text>` | Store information into memory |
| `!memory` | Show memory statistics |
| `!forget <id>` | Remove a specific memory |
| `!decide <question>` | Log a decision to memory |
| `!reject <id>` | Reject a pending decision |
| `!design_diff` | Show recent architecture changes |

---

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────┐
│                  Input Layer                     │
│              Discord Messages                    │
└─────────────────────────┬───────────────────────┘
                          ↓
┌─────────────────────────────────────────────────┐
│              Processing Layer                    │
│    Chunker → MiniLM-384 Embeddings → Metadata   │
└─────────────────────────┬───────────────────────┘
                          ↓
┌─────────────────────────────────────────────────┐
│               Storage Layer                      │
│  chunks │ vec_chunks │ edges │ decisions │ jobs  │
│              SQLite WAL + sqlite-vec             │
└─────────────────────────┬───────────────────────┘
                          ↓
┌─────────────────────────────────────────────────┐
│              Retrieval Layer                     │
│   Vector(50%) + FTS5(30%) + Importance(20%)     │
└─────────────────────────┬───────────────────────┘
                          ↓
┌─────────────────────────────────────────────────┐
│              Evolution Layer                     │
│  build_links │ upgrade_to_core │ topic_tree     │
│         contradiction_detection (weekly)        │
└─────────────────────────────────────────────────┘
```

---

## 🚀 Quick Start

### Prerequisites
- Python 3.12+
- Discord Bot Token
- [Claude Code CLI](https://claude.ai/code) installed and authenticated

### Installation

```bash
git clone https://github.com/chianglianglin/jackbot-core.git
cd jackbot-core

python3 -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

pip install -r requirements.txt

cp .env.example .env
# Edit .env with your API keys

# Initialize memory database
python -m src.memory.init_db

# Copy USER.md template
cp data/memory/USER.md.example data/memory/USER.md
# Edit USER.md with your identity

# Start the bot
python src/bot.py
```

---

## ⚙️ Configuration

```bash
cp .env.example .env
```

| Variable | Description |
|----------|-------------|
| `DISCORD_TOKEN` | Discord bot token |
| `DISCORD_OWNER_ID` | Your Discord user ID |
| `DISCORD_CHANNEL_ID` | Startup notification channel (optional) |
| `CLAUDE_MODEL` | Model name (default: claude-sonnet-4-6) |
| `NOTIFICATION_EMAIL` | Email for daily digest (optional) |

---

## 📁 Project Structure

```
jackbot-core/
├── src/
│   ├── bot.py                 # Discord bot entry point
│   ├── claude_runner.py       # Claude Code CLI wrapper
│   ├── gmail_sender.py        # Email notifications (optional)
│   └── memory/
│       ├── db.py              # Database connection
│       ├── store.py           # Write to memory
│       ├── retrieve.py        # Hybrid retrieval
│       ├── embeddings.py      # MiniLM-384 embeddings
│       ├── chunker.py         # Text chunking
│       ├── worker.py          # Background worker
│       ├── cron.py            # Scheduled tasks
│       ├── build_links.py     # Knowledge graph builder
│       ├── upgrade_to_core.py # Core memory extraction
│       ├── topic_tree.py      # Topic modeling
│       ├── digest.py          # Daily digest generator
│       ├── contradiction.py   # Contradiction detection
│       ├── user_md.py         # USER.md updater
│       ├── daily_log.py       # Daily activity log
│       ├── decide.py          # Decision management
│       ├── init_db.py         # Database initializer
│       └── schema.sql         # Database schema
├── data/
│   └── memory/
│       └── USER.md.example    # User profile template
├── config/
│   └── README.md              # OAuth setup guide
├── .env.example
├── requirements.txt
├── LICENSE
└── README.md
```

---

## 🔧 Memory System Details

### Embedding Model
- **Model**: `paraphrase-multilingual-MiniLM-L12-v2`
- **Dimensions**: 384
- **Languages**: Traditional Chinese, English, 50+ languages
- **Size**: ~220MB (cached by fastembed)
- **Note**: No `passage:`/`query:` prefix needed

### Hybrid Retrieval Formula
```
Final Score = 0.5 × Vector_Score + 0.3 × FTS5_Score + 0.2 × Importance_Score
```

### Scheduled Tasks (Cron)
| Schedule | Task |
|----------|------|
| Every hour :05 | Build knowledge graph links |
| 00:05 daily | Upgrade core memories, update USER.md |
| 00:30 daily | Generate daily digest |
| 01:00 daily | Rebuild topic tree |
| 02:00 Sunday | Detect contradictions |

---

## 🔌 Extend JackBot Core

JackBot Core is designed to be extended. You can add custom input sources by calling `store.write()`:

```python
from memory.db import open_db
from memory.store import write as store_write

db = open_db()
chunk_ids = store_write(
    db,
    content="Your content here",
    source="custom_source",
    source_ref="https://example.com",
    importance=0.7,  # 0.0 - 1.0
)
db.close()
```

---

## 🤝 Contributing

Contributions are welcome!

1. Fork the repository
2. Create your feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

---

## 📄 License

MIT License — see [LICENSE](LICENSE) for details.

---

<div align="center">
Built with ❤️ by <a href="https://github.com/chianglianglin">chianglianglin</a>
</div>
