"""Embedding wrapper around fastembed's multilingual-e5-small ONNX model.
Adapted from Mnemosyne's core/embeddings.py — minimal integration."""
import sqlite3
import struct
import logging
from functools import lru_cache
from typing import List

from pathlib import Path
from fastembed import TextEmbedding

log = logging.getLogger("embeddings")

# 384-dim multilingual sentence transformer.
# fastembed 0.4.2 supported. Does NOT use E5 query/passage asymmetry.
MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
EMBEDDING_DIM = 384
_BASE_DIR = Path(__file__).resolve().parent.parent.parent
CACHE_DIR = str(_BASE_DIR / 'data' / 'fastembed_cache')


@lru_cache(maxsize=1)
def _model() -> TextEmbedding:
    """Lazy-load. Cached ONNX model lives on disk under CACHE_DIR."""
    log.info(f"Loading embedding model: {MODEL_NAME} from cache {CACHE_DIR}")
    return TextEmbedding(model_name=MODEL_NAME, cache_dir=CACHE_DIR)


def embed_text(text: str) -> List[float]:
    """Embed indexed content. Truncates to 8000 chars to avoid OOM on long inputs."""
    result = list(_model().embed([text[:8000]]))
    return result[0].tolist()


def embed_query(text: str) -> List[float]:
    """Embed a query string. Truncates to 1000 chars."""
    result = list(_model().embed([text[:1000]]))
    return result[0].tolist()


def _to_blob(vec: List[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def embed_and_store(db: sqlite3.Connection, chunk_id: int, content: str) -> None:
    vec = embed_text(content)
    blob = _to_blob(vec)
    # Upsert pattern for vec0
    db.execute("DELETE FROM vec_chunks WHERE chunk_id=?", (chunk_id,))
    db.execute("INSERT INTO vec_chunks(chunk_id, embedding) VALUES (?, ?)", (chunk_id, blob))
    db.commit()
