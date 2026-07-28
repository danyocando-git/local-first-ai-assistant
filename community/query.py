"""
Community — Query posts for LLM.
Usage:
  python community/query.py search "trading setups semiconductors"
  python community/query.py author "John Smith"
  python community/query.py recent 48
"""

import sys
from community import db


def _fmt_post(p: dict, i: int = None) -> list[str]:
    prefix = f"  Post {i}" if i else " "
    rel    = f"  (relevance: {p['relevance']})" if "relevance" in p else ""
    lines  = [
        f"{'─'*52}",
        f"{prefix}{rel}",
        f"  Author:    {p['author']}",
        f"  Community: {p['community']}",
        f"  Date:      {p.get('date','N/A')}",
    ]
    if p.get("url"):
        lines.append(f"  URL:       {p['url']}")
    excerpt = p.get("excerpt") or p.get("content", "")
    lines.append(f"\n{excerpt[:600]}\n")
    return lines


def search(query: str, n: int = 5) -> str:
    try:
        hits = db.semantic_search(query, n_results=n)
    except Exception as e:
        return f"Search error: {e}"

    if not hits:
        return "No posts found matching your query."

    lines = [f"\n{'═'*54}", f"  COMMUNITY SEARCH — \"{query}\"", f"  {len(hits)} results", f"{'═'*54}"]
    for i, h in enumerate(hits, 1):
        lines += _fmt_post(h, i)
    lines.append(f"{'═'*54}\n")
    return "\n".join(lines)


def author_updates(author: str, limit: int = 10) -> str:
    posts = db.get_author_posts(author, limit=limit)

    if not posts:
        return f"No posts found from '{author}'. Check the name matches what's in Community."

    lines = [
        f"\n{'═'*54}",
        f"  COMMUNITY — Posts by {author}",
        f"  {len(posts)} most recent",
        f"{'═'*54}",
    ]
    for p in posts:
        lines += _fmt_post(p)
    lines.append(f"{'═'*54}\n")
    return "\n".join(lines)


def recent(hours: int = 48, community: str = None) -> str:
    posts = db.get_recent_posts(hours=hours, community=community)

    label = f"last {hours}h" + (f" in {community}" if community else "")
    if not posts:
        return f"No new posts in the {label}."

    lines = [
        f"\n{'═'*54}",
        f"  COMMUNITY — Recent posts ({label})",
        f"  {len(posts)} posts",
        f"{'═'*54}",
    ]
    for p in posts:
        lines += _fmt_post(p)
    lines.append(f"{'═'*54}\n")
    return "\n".join(lines)


if __name__ == "__main__":
    db.init()

    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    cmd = sys.argv[1].lower()

    if cmd == "search" and len(sys.argv) > 2:
        print(search(" ".join(sys.argv[2:])))
    elif cmd == "author" and len(sys.argv) > 2:
        print(author_updates(" ".join(sys.argv[2:])))
    elif cmd == "recent":
        hours = int(sys.argv[2]) if len(sys.argv) > 2 else 48
        print(recent(hours))
    else:
        print(__doc__)
