"""
Community — SQLite + ChromaDB storage.
SQLite  → structured posts (author, date, community, content)
ChromaDB → semantic search over all post content
"""

import hashlib
import sqlite3
from datetime import datetime
from pathlib import Path

import requests
import chromadb

DB_PATH    = Path(__file__).parent / "community.db"
CHROMA_PATH = Path(__file__).parent / "db"
COLLECTION  = "community_posts"
OLLAMA_URL  = "http://localhost:11434/api/embeddings"
EMBED_MODEL = "nomic-embed-text"


# ── SQLite ────────────────────────────────────────────────────────────

def _conn():
    return sqlite3.connect(str(DB_PATH))


def init():
    with _conn() as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS posts (
                id          TEXT PRIMARY KEY,
                community   TEXT NOT NULL,
                author      TEXT NOT NULL,
                date        TEXT,
                content     TEXT,
                url         TEXT,
                fetched_at  TEXT NOT NULL,
                embedded    INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_posts_author    ON posts(author);
            CREATE INDEX IF NOT EXISTS idx_posts_community ON posts(community);
            CREATE INDEX IF NOT EXISTS idx_posts_date      ON posts(date);
        """)
        # migrate existing installs that don't have the embedded column yet
        try:
            con.execute("ALTER TABLE posts ADD COLUMN embedded INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass


def post_exists(post_id: str) -> bool:
    with _conn() as con:
        return bool(con.execute(
            "SELECT 1 FROM posts WHERE id=?", (post_id,)
        ).fetchone())


def insert_post(post: dict):
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M")
    with _conn() as con:
        con.execute("""
            INSERT OR IGNORE INTO posts (id, community, author, date, content, url, fetched_at)
            VALUES (:id, :community, :author, :date, :content, :url, :fetched_at)
        """, {**post, "fetched_at": now})


def get_author_posts(author: str, limit: int = 20) -> list[dict]:
    with _conn() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """SELECT * FROM posts WHERE author LIKE ?
               ORDER BY fetched_at DESC LIMIT ?""",
            (f"%{author}%", limit)
        ).fetchall()
    return [dict(r) for r in rows]


def get_recent_posts(hours: int = 48, community: str = None) -> list[dict]:
    with _conn() as con:
        con.row_factory = sqlite3.Row
        if community:
            rows = con.execute(
                """SELECT * FROM posts WHERE community=? AND fetched_at >= datetime('now', ?)
                   ORDER BY fetched_at DESC""",
                (community, f"-{hours} hours")
            ).fetchall()
        else:
            rows = con.execute(
                """SELECT * FROM posts WHERE fetched_at >= datetime('now', ?)
                   ORDER BY fetched_at DESC""",
                (f"-{hours} hours",)
            ).fetchall()
    return [dict(r) for r in rows]


# ── ChromaDB (semantic search) ────────────────────────────────────────

def _embed(text: str) -> list[float]:
    resp = requests.post(
        OLLAMA_URL,
        json={"model": EMBED_MODEL, "prompt": text[:2000]},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["embedding"]


def _collection():
    client = chromadb.PersistentClient(path=str(CHROMA_PATH))
    return client.get_or_create_collection(
        name=COLLECTION,
        metadata={"hnsw:space": "cosine"},
    )


def embed_post(post: dict):
    try:
        text = f"Author: {post['author']}\nCommunity: {post['community']}\n\n{post['content']}"
        embedding = _embed(text)
        col = _collection()
        col.add(
            documents=[text],
            embeddings=[embedding],
            ids=[post["id"]],
            metadatas=[{
                "author":    post["author"],
                "community": post["community"],
                "date":      post.get("date", ""),
                "url":       post.get("url", ""),
            }],
        )
        with _conn() as con:
            con.execute("UPDATE posts SET embedded=1 WHERE id=?", (post["id"],))
    except Exception:
        pass  # Ollama may be down; will retry on next fetch via retry_pending_embeds()


def retry_pending_embeds():
    """Re-embed any posts that failed on a previous fetch (e.g. Ollama was down)."""
    with _conn() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT * FROM posts WHERE embedded=0 LIMIT 50"
        ).fetchall()
    for row in rows:
        embed_post(dict(row))


def semantic_search(query: str, n_results: int = 5) -> list[dict]:
    embedding = _embed(query)
    col = _collection()
    results = col.query(query_embeddings=[embedding], n_results=n_results)
    hits = []
    for doc, meta, dist in zip(
        results["documents"][0],
        results["metadatas"][0],
        results["distances"][0],
    ):
        hits.append({
            "author":    meta.get("author", ""),
            "community": meta.get("community", ""),
            "date":      meta.get("date", ""),
            "url":       meta.get("url", ""),
            "relevance": round(1 - dist, 3),
            "excerpt":   doc[:500],
        })
    return hits
