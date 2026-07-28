"""
Ratings — SQLite operations.
DB file: ratings/ratings.db
"""

import sqlite3
from pathlib import Path
from datetime import datetime

DB_PATH = Path(__file__).parent / "ratings.db"


def _conn():
    return sqlite3.connect(str(DB_PATH))


def init():
    with _conn() as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS ratings_data (
                symbol          TEXT PRIMARY KEY,
                ratings_rank      INTEGER,
                rank_label      TEXT,
                vgm_score       TEXT,
                value_score     TEXT,
                growth_score    TEXT,
                momentum_score  TEXT,
                eps_current_yr  REAL,
                eps_next_yr     REAL,
                updated_at      TEXT
            );

            CREATE TABLE IF NOT EXISTS ratings_history (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol      TEXT NOT NULL,
                ratings_rank  INTEGER,
                vgm_score   TEXT,
                recorded_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_history_symbol ON ratings_history(symbol);
            CREATE INDEX IF NOT EXISTS idx_history_date   ON ratings_history(recorded_at);
        """)


def upsert(row: dict):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    row["updated_at"] = now

    with _conn() as con:
        con.execute("""
            INSERT INTO ratings_data
                (symbol, ratings_rank, rank_label, vgm_score, value_score,
                 growth_score, momentum_score, eps_current_yr, eps_next_yr, updated_at)
            VALUES
                (:symbol, :ratings_rank, :rank_label, :vgm_score, :value_score,
                 :growth_score, :momentum_score, :eps_current_yr, :eps_next_yr, :updated_at)
            ON CONFLICT(symbol) DO UPDATE SET
                ratings_rank     = COALESCE(excluded.ratings_rank,     ratings_data.ratings_rank),
                rank_label     = COALESCE(excluded.rank_label,     ratings_data.rank_label),
                vgm_score      = COALESCE(excluded.vgm_score,      ratings_data.vgm_score),
                value_score    = COALESCE(excluded.value_score,     ratings_data.value_score),
                growth_score   = COALESCE(excluded.growth_score,    ratings_data.growth_score),
                momentum_score = COALESCE(excluded.momentum_score,  ratings_data.momentum_score),
                eps_current_yr = COALESCE(excluded.eps_current_yr,  ratings_data.eps_current_yr),
                eps_next_yr    = COALESCE(excluded.eps_next_yr,     ratings_data.eps_next_yr),
                updated_at     = excluded.updated_at
        """, row)

        # Append to history (once per day per symbol)
        today = now[:10]
        exists = con.execute(
            "SELECT 1 FROM ratings_history WHERE symbol=? AND recorded_at LIKE ?",
            (row["symbol"], f"{today}%")
        ).fetchone()

        if not exists:
            con.execute(
                "INSERT INTO ratings_history (symbol, ratings_rank, vgm_score, recorded_at) VALUES (?,?,?,?)",
                (row["symbol"], row["ratings_rank"], row["vgm_score"], now)
            )


def get_all() -> list[dict]:
    with _conn() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT * FROM ratings_data ORDER BY ratings_rank ASC, symbol ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_symbol(symbol: str) -> dict | None:
    with _conn() as con:
        con.row_factory = sqlite3.Row
        row = con.execute(
            "SELECT * FROM ratings_data WHERE symbol=?", (symbol.upper(),)
        ).fetchone()
    return dict(row) if row else None


def get_history(symbol: str, days: int = 30) -> list[dict]:
    # NOTE: 'days' is a row LIMIT, not a date filter — rename avoids confusion
    with _conn() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """SELECT ratings_rank, vgm_score, recorded_at
               FROM ratings_history
               WHERE symbol=?
               ORDER BY recorded_at DESC
               LIMIT ?""",
            (symbol.upper(), days)
        ).fetchall()
    return [dict(r) for r in rows]


def get_by_rank(rank: int) -> list[dict]:
    with _conn() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT * FROM ratings_data WHERE ratings_rank=? ORDER BY symbol",
            (rank,)
        ).fetchall()
    return [dict(r) for r in rows]
