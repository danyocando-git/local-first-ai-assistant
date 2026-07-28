"""
Ratings — Daily fetch for all tickers in buy_zones.csv.
Loads saved session, scrapes each ticker page, stores to SQLite.

Usage:
  cd ~/home-ai && venv/bin/python ratings/fetch.py
  venv/bin/python ratings/fetch.py NVDA AMD     ← specific tickers only
"""

import sys
import time
import random
import re
from pathlib import Path

import pandas as pd
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

# Needed when this file runs as `python ratings/fetch.py` (the cron and the
# dashboard's new-ticker trigger both invoke it this way): Python only adds
# this script's own directory (ratings/) to sys.path, not the project root, so
# `from ratings import db` fails with ModuleNotFoundError otherwise.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ratings import db

STATE_FILE   = Path(__file__).parent / "storage_state.json"
BUY_ZONES    = Path(__file__).parent.parent / "buy_zones.csv"
RANK_LABELS  = {1: "Strong Buy", 2: "Buy", 3: "Hold", 4: "Sell", 5: "Strong Sell"}


def _load_tickers() -> list[str]:
    df = pd.read_csv(BUY_ZONES)
    return df["symbol"].str.upper().tolist()


def _extract(page, symbol: str) -> dict:
    """Extract Ratings data from a loaded ticker page."""
    data = {
        "symbol":        symbol,
        "ratings_rank":    None,
        "rank_label":    None,
        "vgm_score":     None,
        "value_score":   None,
        "growth_score":  None,
        "momentum_score": None,
        "eps_current_yr": None,
        "eps_next_yr":    None,
    }

    text = page.inner_text("body")

    # ── Ratings Rank ──────────────────────────────────────
    # Try structured selector first, fall back to regex
    try:
        rank_el = page.query_selector(".zr_rankbox .rank_view, .rank-icon, [class*='rank_view']")
        if rank_el:
            rank_text = rank_el.inner_text().strip()
            m = re.search(r"\b([1-5])\b", rank_text)
            if m:
                data["ratings_rank"] = int(m.group(1))
    except Exception:
        pass

    if data["ratings_rank"] is None:
        # Regex fallback on full page text
        m = re.search(r"Ratings Rank\D{0,20}([1-5])", text)
        if m:
            data["ratings_rank"] = int(m.group(1))

    if data["ratings_rank"]:
        data["rank_label"] = RANK_LABELS.get(data["ratings_rank"], "")

    # ── VGM / Value / Growth / Momentum scores ─────────
    # Ratings format: "{VGM}\xa0Value | {Value}\xa0Growth | {Growth}\xa0Momentum | {Momentum}\xa0VGM"
    m = re.search(
        r"([A-F])[\xa0\s]+Value\s*\|\s*([A-F])[\xa0\s]+Growth\s*\|\s*([A-F])[\xa0\s]+Momentum\s*\|\s*([A-F])[\xa0\s]+VGM",
        text, re.IGNORECASE
    )
    if m:
        data["vgm_score"]      = m.group(1).upper()
        data["value_score"]    = m.group(2).upper()
        data["growth_score"]   = m.group(3).upper()
        data["momentum_score"] = m.group(4).upper()
    else:
        # Fallback: individual patterns
        for score_name, patterns in [
            ("vgm_score",      [r"VGM\s*Score\D{0,10}([A-F])", r"\bVGM\b[:\s]{0,5}([A-F])\b"]),
            ("value_score",    [r"Value\s*Score\D{0,10}([A-F])", r"Value\s*\|\s*([A-F])"]),
            ("growth_score",   [r"Growth\s*Score\D{0,10}([A-F])", r"Growth\s*\|\s*([A-F])"]),
            ("momentum_score", [r"Momentum\s*Score\D{0,10}([A-F])", r"Momentum\s*\|\s*([A-F])"]),
        ]:
            for pattern in patterns:
                m2 = re.search(pattern, text, re.IGNORECASE)
                if m2:
                    data[score_name] = m2.group(1).upper()
                    break

    # ── EPS Estimates ────────────────────────────────────
    eps_matches = re.findall(
        r"(?:Current Year|FY\d{4})\D{0,30}\$([\d.]+)",
        text, re.IGNORECASE
    )
    if len(eps_matches) >= 1:
        try:
            data["eps_current_yr"] = float(eps_matches[0])
        except ValueError:
            pass
    if len(eps_matches) >= 2:
        try:
            data["eps_next_yr"] = float(eps_matches[1])
        except ValueError:
            pass

    return data


def fetch(tickers: list[str]):
    if not STATE_FILE.exists():
        print("✗ No session found. Run: venv/bin/python ratings/login.py")
        sys.exit(1)

    db.init()

    print(f"\n{'═'*54}")
    print("  Ratings — Fetching data")
    print(f"  {len(tickers)} tickers")
    print(f"{'═'*54}\n")

    ok_count  = 0
    err_count = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        ctx = browser.new_context(
            storage_state=str(STATE_FILE),
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/136.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
            locale="en-US",
            timezone_id="America/New_York",
        )
        ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        page = ctx.new_page()

        for i, symbol in enumerate(tickers, 1):
            url = f"https://www.ratings.com/stock/quote/{symbol}"
            try:
                page.goto(url, wait_until="networkidle", timeout=30_000)
                time.sleep(random.uniform(2.0, 3.5))

                # Check if redirected to login
                if "signin" in page.url or "login" in page.url or "ratings.com/sign" in page.url:
                    print(f"  ! Session expired — re-run ratings/login.py")
                    break

                row = _extract(page, symbol)
                if row.get("ratings_rank") is None and row.get("vgm_score") is None:
                    print(f"  [{i:2}/{len(tickers)}] {symbol:6}  ! Empty extract — skipping upsert to protect existing data")
                    err_count += 1
                    continue
                db.upsert(row)

                rank_str = f"Rank {row['ratings_rank']} ({row['rank_label']})" if row["ratings_rank"] else "Rank N/A"
                vgm_str  = f"VGM: {row['vgm_score']}" if row["vgm_score"] else "VGM: N/A"
                print(f"  [{i:2}/{len(tickers)}] {symbol:6}  {rank_str:25}  {vgm_str}")
                ok_count += 1

            except PWTimeout:
                print(f"  [{i:2}/{len(tickers)}] {symbol:6}  ✗ Timeout")
                err_count += 1
            except Exception as e:
                print(f"  [{i:2}/{len(tickers)}] {symbol:6}  ✗ {e}")
                err_count += 1

            # Longer pause every 10 tickers
            if i % 10 == 0:
                time.sleep(random.uniform(3.0, 5.0))

        browser.close()

    print(f"\n  Done. ✓ {ok_count} updated  ✗ {err_count} errors")
    print(f"  DB: {db.DB_PATH}\n")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        tickers = [t.upper() for t in sys.argv[1:]]
    else:
        tickers = _load_tickers()

    fetch(tickers)
