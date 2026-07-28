"""
the service (the analyst, Ratings) — SQLite operations.
DB file: ratings/portfolio.db

Column mapping for the "All Trades" export (inferred from cross-referencing the
web portfolio table at ratings.com/svc/index.php, not from an explicit header —
the export has no header row):
  Company; Symbol; EntryDate; Type; EntryPrice; LastPrice; ExitDate; ExitPrice; ReturnPct
ExitDate "0000-00-00" / ExitPrice "0" mean the position is still open — LastPrice
is then the live price at export time, not a sale price.
"""

import csv
import sqlite3
from pathlib import Path
from datetime import datetime

DB_PATH = Path(__file__).parent / "portfolio.db"


def _conn():
    return sqlite3.connect(str(DB_PATH))


def init():
    with _conn() as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS svc_trades (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                company     TEXT NOT NULL,
                symbol      TEXT NOT NULL,
                trade_type  TEXT,
                entry_date  TEXT,
                entry_price REAL,
                last_price  REAL,
                exit_date   TEXT,
                exit_price  REAL,
                return_pct  REAL,
                is_open     INTEGER NOT NULL,
                imported_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_trades_symbol ON svc_trades(symbol);
            CREATE INDEX IF NOT EXISTS idx_trades_open   ON svc_trades(is_open);

            CREATE TABLE IF NOT EXISTS commentary (
                cid         TEXT PRIMARY KEY,
                post_date   TEXT,
                title       TEXT,
                body        TEXT,
                fetched_at  TEXT NOT NULL
            );
        """)


def _parse_price(s: str) -> float | None:
    s = (s or "").strip().replace(",", ".")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def import_all_trades_csv(csv_path: str) -> dict:
    """One-time / re-runnable import of the 'All Trades for the service' export.
    Excel (Spanish locale) format: BOM, ';' delimiter, ',' decimal, no header,
    first two lines are a title row and a blank row.
    Re-importing replaces the whole table (the export is a full history dump
    each time, not incremental) so this stays idempotent."""
    init()
    rows_in = []
    with open(csv_path, encoding="utf-8-sig") as f:
        reader = csv.reader(f, delimiter=";")
        for i, r in enumerate(reader):
            if i < 2 or not r or not r[0].strip():
                continue
            if len(r) < 9:
                continue
            company, symbol, entry_date, trade_type, entry_price, \
                last_price, exit_date, exit_price, return_pct = r[:9]

            exit_date = exit_date.strip()
            is_open = exit_date in ("", "0000-00-00")

            rows_in.append({
                "company":     company.strip(),
                "symbol":      symbol.strip().upper(),
                "trade_type":  trade_type.strip(),
                "entry_date":  entry_date.strip(),
                "entry_price": _parse_price(entry_price),
                "last_price":  _parse_price(last_price),
                "exit_date":   None if is_open else exit_date,
                "exit_price":  None if is_open else _parse_price(exit_price),
                "return_pct":  _parse_price(return_pct),
                "is_open":     1 if is_open else 0,
                "imported_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            })

    return _replace_all(rows_in)


def import_all_trades_xlsx(xlsx_path: str) -> dict:
    """Import the 'All Trades for the service' export in its native .xlsx form —
    downloaded directly via ratings.portfolio.download_trades_export(), same file
    the user got when he exported manually. No locale/decimal-separator guessing
    needed since pandas+openpyxl reads the real numeric/date cell types."""
    import pandas as pd
    init()
    df = pd.read_excel(xlsx_path, header=None)

    rows_in = []
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    for _, r in df.iloc[2:].iterrows():
        if pd.isna(r[0]) or not str(r[0]).strip():
            continue

        exit_date_raw = r[6]
        exit_date = str(exit_date_raw).strip() if not pd.isna(exit_date_raw) else ""
        is_open = exit_date in ("", "0000-00-00")

        rows_in.append({
            "company":     str(r[0]).strip(),
            "symbol":      str(r[1]).strip().upper(),
            "trade_type":  str(r[3]).strip(),
            "entry_date":  str(r[2]).strip() if not pd.isna(r[2]) else None,
            "entry_price": float(r[4]) if not pd.isna(r[4]) else None,
            "last_price":  float(r[5]) if not pd.isna(r[5]) else None,
            "exit_date":   None if is_open else exit_date,
            "exit_price":  None if is_open or pd.isna(r[7]) else float(r[7]),
            "return_pct":  float(r[8]) if not pd.isna(r[8]) else None,
            "is_open":     1 if is_open else 0,
            "imported_at": now,
        })

    return _replace_all(rows_in)


def _replace_all(rows_in: list[dict]) -> dict:
    with _conn() as con:
        con.execute("DELETE FROM svc_trades")
        con.executemany("""
            INSERT INTO svc_trades
                (company, symbol, trade_type, entry_date, entry_price,
                 last_price, exit_date, exit_price, return_pct, is_open, imported_at)
            VALUES
                (:company, :symbol, :trade_type, :entry_date, :entry_price,
                 :last_price, :exit_date, :exit_price, :return_pct, :is_open, :imported_at)
        """, rows_in)

    return {"imported": len(rows_in)}


def get_open_positions() -> list[dict]:
    with _conn() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT * FROM svc_trades WHERE is_open=1 ORDER BY entry_date DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_closed_trades(symbol: str | None = None, limit: int = 50) -> list[dict]:
    with _conn() as con:
        con.row_factory = sqlite3.Row
        if symbol:
            rows = con.execute(
                """SELECT * FROM svc_trades WHERE is_open=0 AND symbol=?
                   ORDER BY exit_date DESC LIMIT ?""",
                (symbol.upper(), limit)
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM svc_trades WHERE is_open=0 ORDER BY exit_date DESC LIMIT ?",
                (limit,)
            ).fetchall()
    return [dict(r) for r in rows]


def get_symbol_history(symbol: str) -> list[dict]:
    with _conn() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT * FROM svc_trades WHERE symbol=? ORDER BY entry_date DESC",
            (symbol.upper(),)
        ).fetchall()
    return [dict(r) for r in rows]


def stats() -> dict:
    """Basic win-rate / return stats over closed trades — a first cut for the
    future algorithm the developer/the user want to build on top of this data."""
    with _conn() as con:
        con.row_factory = sqlite3.Row
        row = con.execute("""
            SELECT
                COUNT(*)                                   AS total_closed,
                SUM(CASE WHEN return_pct > 0 THEN 1 ELSE 0 END) AS wins,
                AVG(return_pct)                             AS avg_return_pct,
                MAX(return_pct)                             AS best_return_pct,
                MIN(return_pct)                             AS worst_return_pct
            FROM svc_trades WHERE is_open=0
        """).fetchone()
    d = dict(row)
    d["win_rate_pct"] = (d["wins"] / d["total_closed"] * 100) if d["total_closed"] else None
    return d


def commentary_cid_exists(cid: str) -> bool:
    with _conn() as con:
        row = con.execute("SELECT 1 FROM commentary WHERE cid=?", (cid,)).fetchone()
    return row is not None


def upsert_commentary(cid: str, post_date: str, title: str, body: str):
    with _conn() as con:
        con.execute("""
            INSERT INTO commentary (cid, post_date, title, body, fetched_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(cid) DO UPDATE SET
                post_date  = excluded.post_date,
                title      = excluded.title,
                body       = excluded.body,
                fetched_at = excluded.fetched_at
        """, (cid, post_date, title, body, datetime.now().strftime("%Y-%m-%d %H:%M")))


def get_recent_commentary(limit: int = 5) -> list[dict]:
    with _conn() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT * FROM commentary ORDER BY post_date DESC LIMIT ?",
            (limit,)
        ).fetchall()
    return [dict(r) for r in rows]
