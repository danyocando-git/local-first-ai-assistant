"""
Email RAG — Query
Usage: python email_rag/query.py "meeting with Jan about the Warsaw deal"
"""

import sys
from pathlib import Path

import requests
import chromadb

OLLAMA_URL  = "http://localhost:11434/api/embeddings"
EMBED_MODEL = "nomic-embed-text"
DB_PATH     = Path(__file__).parent / "db"
COLLECTION  = "user_emails"


def _embed(text: str) -> list[float]:
    resp = requests.post(
        OLLAMA_URL,
        json={"model": EMBED_MODEL, "prompt": text},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["embedding"]


def search(query: str, n_results: int = 5) -> list[dict]:
    client     = chromadb.PersistentClient(path=str(DB_PATH))
    collection = client.get_collection(name=COLLECTION)
    embedding  = _embed(query)

    results = collection.query(query_embeddings=[embedding], n_results=n_results)

    hits = []
    for doc, meta, dist in zip(
        results["documents"][0],
        results["metadatas"][0],
        results["distances"][0],
    ):
        hits.append({
            "subject":   meta.get("subject", ""),
            "from":      meta.get("from", ""),
            "date":      meta.get("date", ""),
            "relevance": round(1 - dist, 3),
            "excerpt":   doc[:600],
        })
    return hits


def format_results(hits: list[dict]) -> str:
    if not hits:
        return "No emails found matching your query."

    lines = [f"Found {len(hits)} relevant emails:\n"]
    for i, h in enumerate(hits, 1):
        lines.append(f"{'─'*52}")
        lines.append(f"  Email {i}  (relevance: {h['relevance']})")
        lines.append(f"  From:    {h['from']}")
        lines.append(f"  Date:    {h['date']}")
        lines.append(f"  Subject: {h['subject']}")
        lines.append(f"\n{h['excerpt']}\n")
    return "\n".join(lines)


if __name__ == "__main__":
    query = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else input("Search emails: ").strip()
    if not query:
        sys.exit(0)
    try:
        print(format_results(search(query)))
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
