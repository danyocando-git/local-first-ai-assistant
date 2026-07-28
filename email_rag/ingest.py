"""
Email RAG — Ingestion Pipeline
Usage: python ingest.py path/to/archive.pst [path/to/more.pst ...]

Converts .pst files to mbox via readpst, extracts emails,
embeds via Ollama (nomic-embed-text) and stores in ChromaDB.
Resumable: skips already-indexed emails (hash-based dedup).

Prerequisites:
  ollama pull nomic-embed-text
"""

import mailbox
import subprocess
import sys
import hashlib
import re
from pathlib import Path
from email.header import decode_header

import requests
import chromadb

OLLAMA_URL  = "http://localhost:11434/api/embeddings"
EMBED_MODEL = "nomic-embed-text"
DB_PATH     = Path(__file__).parent / "db"
COLLECTION  = "user_emails"
CHUNK_SIZE  = 1000
BATCH_SIZE  = 20   # Ollama processes one-at-a-time; batch = progress checkpoint


# ── Ollama embedding ──────────────────────────────────────────────────

def _embed(text: str) -> list[float]:
    resp = requests.post(
        OLLAMA_URL,
        json={"model": EMBED_MODEL, "prompt": text},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["embedding"]


def _embed_batch(texts: list[str]) -> list[list[float]]:
    return [_embed(t) for t in texts]


# ── Text helpers ──────────────────────────────────────────────────────

def decode_header_str(value):
    if not value:
        return ""
    parts = decode_header(value)
    out = []
    for raw, enc in parts:
        if isinstance(raw, bytes):
            out.append(raw.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(str(raw))
    return " ".join(out).strip()


def strip_html(html):
    from bs4 import BeautifulSoup
    try:
        return BeautifulSoup(html, "html.parser").get_text(separator=" ")
    except Exception:
        return re.sub(r"<[^>]+>", " ", html)


def get_body(msg):
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            text = payload.decode(charset, errors="replace")
            if ct == "text/plain":
                body = text
                break
            if ct == "text/html" and not body:
                body = strip_html(text)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            body = payload.decode(charset, errors="replace")
            if msg.get_content_type() == "text/html":
                body = strip_html(body)
    return re.sub(r"\s+", " ", body).strip()


def chunk_text(text: str, size=CHUNK_SIZE, overlap=100) -> list[str]:
    chunks = []
    start = 0
    while start < len(text):
        chunks.append(text[start : start + size])
        start += size - overlap
    return chunks


# ── PST → mbox ───────────────────────────────────────────────────────

def pst_to_mbox(pst_path: Path, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["readpst", "-o", str(out_dir), "-r", str(pst_path)],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"readpst failed:\n{result.stderr}")
    return [f for f in out_dir.rglob("*") if f.is_file()]


# ── Main ingestion ────────────────────────────────────────────────────

def ingest(pst_paths: list[Path]):
    print(f"\n{'═'*56}")
    print("  the user Email RAG — Ingestion")
    print(f"{'═'*56}\n")

    # Verify Ollama + model available
    try:
        _embed("test")
        print(f"✓ Ollama: {EMBED_MODEL} ready\n")
    except Exception as e:
        print(f"✗ Ollama not available: {e}")
        print(f"  Make sure Ollama is running and run: ollama pull {EMBED_MODEL}")
        sys.exit(1)

    client = chromadb.PersistentClient(path=str(DB_PATH))
    collection = client.get_or_create_collection(
        name=COLLECTION,
        metadata={"hnsw:space": "cosine"},
    )
    print(f"ChromaDB: {collection.count()} documents already indexed.\n")

    total_added   = 0
    total_skipped = 0

    for pst_path in pst_paths:
        print(f"▶ Processing: {pst_path.name}")
        mbox_dir = pst_path.parent / (pst_path.stem + "_mbox")

        try:
            mbox_files = pst_to_mbox(pst_path, mbox_dir)
        except RuntimeError as e:
            print(f"  ✗ {e}")
            continue
        print(f"  {len(mbox_files)} mbox files extracted.\n")

        for mbox_file in mbox_files:
            try:
                mbox = mailbox.mbox(str(mbox_file))
            except Exception as e:
                print(f"  Skipping {mbox_file.name}: {e}")
                continue

            docs, ids, metas = [], [], []

            for msg in mbox:
                subject = decode_header_str(msg.get("Subject", ""))
                sender  = decode_header_str(msg.get("From", ""))
                date    = str(msg.get("Date", ""))
                body    = get_body(msg)

                if not subject and not body:
                    continue

                uid = hashlib.md5(
                    f"{sender}{date}{subject}{body[:200]}".encode()
                ).hexdigest()
                full_text = f"Subject: {subject}\nFrom: {sender}\nDate: {date}\n\n{body}"

                for i, chunk in enumerate(chunk_text(full_text)):
                    docs.append(chunk)
                    ids.append(f"{uid}_{i}")
                    metas.append({
                        "subject": subject[:200],
                        "from":    sender[:200],
                        "date":    date[:100],
                        "chunk":   i,
                    })

            if not docs:
                continue

            # Embed + add in batches — skip already-indexed IDs before embedding
            for start in range(0, len(docs), BATCH_SIZE):
                batch_docs  = docs[start : start + BATCH_SIZE]
                batch_ids   = ids[start : start + BATCH_SIZE]
                batch_metas = metas[start : start + BATCH_SIZE]

                # Dedup within batch (Outlook PST can have duplicate messages)
                seen = set()
                deduped = [(d, i, m) for d, i, m in zip(batch_docs, batch_ids, batch_metas)
                           if i not in seen and not seen.add(i)]
                if not deduped:
                    continue
                batch_docs, batch_ids, batch_metas = zip(*deduped)

                # Skip IDs already in ChromaDB (resumable ingest)
                existing = set(collection.get(ids=list(batch_ids))["ids"])
                new = [(d, i, m) for d, i, m in zip(batch_docs, batch_ids, batch_metas)
                       if i not in existing]
                if not new:
                    total_skipped += len(batch_ids)
                    continue
                batch_docs, batch_ids, batch_metas = zip(*new)
                total_skipped += len(existing)

                embeddings = _embed_batch(list(batch_docs))

                try:
                    collection.add(
                        documents=list(batch_docs),
                        embeddings=embeddings,
                        ids=list(batch_ids),
                        metadatas=list(batch_metas),
                    )
                    total_added += len(batch_docs)
                except Exception as e:
                    print(f"  ! Batch error: {e}")
                    total_skipped += len(batch_docs)

            print(f"  ✓ {mbox_file.name}: {len(docs)} chunks")

    print(f"\n{'═'*56}")
    print(f"  Done. Added: {total_added}  |  Skipped (dupes): {total_skipped}")
    print(f"  Total in DB: {collection.count()}")
    print(f"  DB: {DB_PATH}")
    print(f"{'═'*56}\n")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python email_rag/ingest.py archive.pst [archive2.pst ...]")
        sys.exit(1)

    paths = [Path(p) for p in sys.argv[1:]]
    missing = [p for p in paths if not p.exists()]
    if missing:
        for p in missing:
            print(f"✗ File not found: {p}")
        sys.exit(1)

    ingest(paths)
