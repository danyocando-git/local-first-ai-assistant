"""
Ratings — Query SQLite and format results for LLM.
Usage:
  python ratings/query.py all
  python ratings/query.py rank 1
  python ratings/query.py symbol NVDA
  python ratings/query.py history NVDA
"""

import sys
from ratings import db

RANK_LABELS = {1: "Strong Buy", 2: "Buy", 3: "Hold", 4: "Sell", 5: "Strong Sell"}
RANK_EMOJI  = {1: "★★★★★", 2: "★★★★", 3: "★★★", 4: "★★", 5: "★"}


def _row_line(r: dict) -> str:
    rank  = r["ratings_rank"] or "?"
    label = r["rank_label"] or RANK_LABELS.get(rank, "")
    vgm   = r["vgm_score"] or "?"
    val   = r["value_score"] or "?"
    grw   = r["growth_score"] or "?"
    mom   = r["momentum_score"] or "?"
    eps_c = f"${r['eps_current_yr']:.2f}" if r["eps_current_yr"] else "N/A"
    eps_n = f"${r['eps_next_yr']:.2f}"    if r["eps_next_yr"]    else "N/A"
    return (
        f"  {r['symbol']:6}  Rank {rank} {label:12} "
        f"VGM:{vgm}  V:{val} G:{grw} M:{mom}  "
        f"EPS {eps_c}/{eps_n}"
    )


def format_all() -> str:
    rows = db.get_all()
    if not rows:
        return "No Ratings data in DB yet. Run: venv/bin/python ratings/fetch.py"

    lines = [
        f"\n{'═'*70}",
        f"  RATINGS RATINGS — All tickers ({len(rows)})",
        f"  Updated: {rows[0]['updated_at'] if rows else 'N/A'}",
        f"{'═'*70}",
    ]

    for rank in range(1, 6):
        group = [r for r in rows if r["ratings_rank"] == rank]
        if group:
            lines.append(f"\n  {RANK_EMOJI[rank]}  Rank {rank} — {RANK_LABELS[rank]} ({len(group)})")
            for r in group:
                lines.append(_row_line(r))

    unrated = [r for r in rows if not r["ratings_rank"]]
    if unrated:
        lines.append(f"\n  —  No Ratings data ({len(unrated)})")
        for r in unrated:
            lines.append(f"  {r['symbol']}")

    lines.append(f"\n{'═'*70}\n")
    return "\n".join(lines)


def format_rank(rank: int) -> str:
    rows = db.get_by_rank(rank)
    label = RANK_LABELS.get(rank, "")
    if not rows:
        return f"No tickers with Ratings Rank {rank} ({label}) in DB."

    lines = [
        f"\n{'═'*70}",
        f"  RATINGS RANK {rank} — {label}  ({len(rows)} tickers)",
        f"{'═'*70}",
    ]
    for r in rows:
        lines.append(_row_line(r))
    lines.append(f"\n{'═'*70}\n")
    return "\n".join(lines)


def format_symbol(symbol: str) -> str:
    r = db.get_symbol(symbol)
    if not r:
        return f"No Ratings data for {symbol}. Run fetch first."

    history = db.get_history(symbol, days=10)

    eps_c = f"${r['eps_current_yr']:.2f}" if r['eps_current_yr'] else 'N/A'
    eps_n = f"${r['eps_next_yr']:.2f}"    if r['eps_next_yr']    else 'N/A'

    lines = [
        f"\n{'═'*54}",
        f"  RATINGS — {symbol}",
        f"  Updated: {r['updated_at']}",
        f"{'═'*54}",
        "",
        f"  Ratings Rank : {r['ratings_rank']} — {r['rank_label'] or ''}",
        f"  VGM Score  : {r['vgm_score'] or 'N/A'}",
        f"  Value      : {r['value_score'] or 'N/A'}",
        f"  Growth     : {r['growth_score'] or 'N/A'}",
        f"  Momentum   : {r['momentum_score'] or 'N/A'}",
        f"  EPS (CY)   : {eps_c}",
        f"  EPS (NY)   : {eps_n}",
    ]

    if history:
        lines += ["", "  Recent history (rank / VGM):"]
        for h in history[:7]:
            lines.append(f"    {h['recorded_at'][:10]}  Rank {h['ratings_rank']}  VGM:{h['vgm_score']}")

    lines.append(f"\n{'═'*54}\n")
    return "\n".join(lines)


if __name__ == "__main__":
    db.init()

    if len(sys.argv) < 2 or sys.argv[1] == "all":
        print(format_all())

    elif sys.argv[1] == "rank" and len(sys.argv) > 2:
        print(format_rank(int(sys.argv[2])))

    elif sys.argv[1] == "symbol" and len(sys.argv) > 2:
        print(format_symbol(sys.argv[2].upper()))

    else:
        print(__doc__)
