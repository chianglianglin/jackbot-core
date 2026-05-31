-- JackBot v3 schema (5 core tables + FTS5 dual index + vec virtual table)

PRAGMA journal_mode = WAL;
-- PRAGMA synchronous = NORMAL;  -- TODO P3-B: 移到 db.py helper,改在每次 open connection 後設定 (connection-scoped pragma)
PRAGMA foreign_keys = ON;

-- =============================================================
-- chunks: 主要記憶單位。所有對話、檔案、決議都以 chunk 為原子。
-- =============================================================
CREATE TABLE IF NOT EXISTS chunks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    content         TEXT NOT NULL,
    source          TEXT NOT NULL,           -- 'discord', 'claude_code', 'web_fetch', 'user_decide', 'legacy_v1', 'system'
    source_ref      TEXT,                    -- 來源識別(Discord message id / file path / URL)
    importance      REAL NOT NULL DEFAULT 0.5, -- 0.0-1.0, !decide 自動設 1.0
    t_created       INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    t_valid_from    INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    t_invalid_at    INTEGER,                 -- NULL = 仍有效;有值 = 失效時間
    metadata        TEXT                     -- JSON,擴充用
);

CREATE INDEX IF NOT EXISTS idx_chunks_source ON chunks(source);
CREATE INDEX IF NOT EXISTS idx_chunks_importance ON chunks(importance DESC);
CREATE INDEX IF NOT EXISTS idx_chunks_t_created ON chunks(t_created DESC);
CREATE INDEX IF NOT EXISTS idx_chunks_valid ON chunks(t_invalid_at) WHERE t_invalid_at IS NULL;

-- =============================================================
-- edges: chunk 之間的關聯(M2 build_links cron 會填)
-- =============================================================
CREATE TABLE IF NOT EXISTS edges (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    src_chunk_id    INTEGER NOT NULL,
    dst_chunk_id    INTEGER NOT NULL,
    relation        TEXT NOT NULL,           -- 'similar_to', 'contradicts', 'version_of', 'references'
    weight          REAL NOT NULL DEFAULT 1.0,
    t_created       INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    FOREIGN KEY (src_chunk_id) REFERENCES chunks(id) ON DELETE CASCADE,
    FOREIGN KEY (dst_chunk_id) REFERENCES chunks(id) ON DELETE CASCADE,
    UNIQUE(src_chunk_id, dst_chunk_id, relation)
);

CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src_chunk_id);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst_chunk_id);

-- =============================================================
-- decisions: 使用者明示的決議(!decide / !reject)
-- =============================================================
CREATE TABLE IF NOT EXISTS decisions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    chunk_id        INTEGER NOT NULL,
    topic           TEXT NOT NULL,           -- e.g. 'jackbot_v3_memory_architecture'
    verdict         TEXT NOT NULL,           -- 'adopt', 'reject', 'defer'
    rationale       TEXT,
    t_decided       INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    FOREIGN KEY (chunk_id) REFERENCES chunks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_decisions_topic ON decisions(topic);

-- =============================================================
-- jobs: Durable job queue(P3 用)
-- =============================================================
CREATE TABLE IF NOT EXISTS jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT NOT NULL,           -- 'embed', 'build_links', 'upgrade_to_core', 'digest_daily', ...
    payload         TEXT,                    -- JSON
    status          TEXT NOT NULL DEFAULT 'pending', -- 'pending', 'running', 'done', 'failed'
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    t_created       INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    t_started       INTEGER,
    t_finished      INTEGER
);

CREATE INDEX IF NOT EXISTS idx_jobs_status_kind ON jobs(status, kind);
CREATE INDEX IF NOT EXISTS idx_jobs_t_created ON jobs(t_created);

-- =============================================================
-- FTS5 dual index:trigram(短查詢友善) + ngram 2-4 字(中文友善)
-- =============================================================
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts_trigram USING fts5(
    content,
    content=chunks,
    content_rowid=id,
    tokenize='trigram'
);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts_ngram USING fts5(
    content,
    content=chunks,
    content_rowid=id,
    tokenize="unicode61 remove_diacritics 2"
);

-- Triggers to keep FTS indexes in sync
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts_trigram(rowid, content) VALUES (new.id, new.content);
    INSERT INTO chunks_fts_ngram(rowid, content) VALUES (new.id, new.content);
END;

CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts_trigram(chunks_fts_trigram, rowid, content) VALUES('delete', old.id, old.content);
    INSERT INTO chunks_fts_ngram(chunks_fts_ngram, rowid, content) VALUES('delete', old.id, old.content);
END;

CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts_trigram(chunks_fts_trigram, rowid, content) VALUES('delete', old.id, old.content);
    INSERT INTO chunks_fts_ngram(chunks_fts_ngram, rowid, content) VALUES('delete', old.id, old.content);
    INSERT INTO chunks_fts_trigram(rowid, content) VALUES (new.id, new.content);
    INSERT INTO chunks_fts_ngram(rowid, content) VALUES (new.id, new.content);
END;

-- =============================================================
-- vec_chunks: sqlite-vec virtual table(在 Python 載入 extension 後建立)
-- =============================================================
-- 注意:這張表必須在 Python 程式裡 load_extension('vec0') 之後才能建,
-- 不能寫在這個 .sql 檔。P1-D 的 init script 會處理。

-- =============================================================
-- schema_version: 追蹤遷移狀態
-- =============================================================
CREATE TABLE IF NOT EXISTS schema_version (
    version         INTEGER PRIMARY KEY,
    applied_at      INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    description     TEXT
);

INSERT OR IGNORE INTO schema_version (version, description) VALUES (1, 'v3 M1 P1 initial schema');
