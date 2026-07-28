from flask import Flask, render_template_string, jsonify, request
import pandas as pd
import yfinance as yf
import math
import sys
import re
import subprocess
import threading
import time as _time
from pathlib import Path
from dotenv import load_dotenv
from zoneinfo import ZoneInfo

try:
    import requests as _requests
except ImportError:
    _requests = None

sys.path.insert(0, str(Path(__file__).parent))
from ratings import db as ratings_db
from ratings import portfolio_db

load_dotenv(Path(__file__).parent / ".env")
app = Flask(__name__)
ET = ZoneInfo("America/New_York")

# ── In-memory cache ────────────────────────────────────────────────────────────
_cache: dict = {}          # symbol → full data dict (prices + ratings + zones)
_cache_lock = threading.Lock()
_last_price_update = 0.0
_last_full_update  = 0.0
PRICE_INTERVAL = 2         # seconds between price refreshes (single batched Yahoo quote call, ~0.15s for 50 tickers)
FULL_INTERVAL  = 300       # seconds between full refreshes (chart, ratings) — pre/post moved to the 2s price loop


_zones_cache: dict = {}
_zones_mtime: float = 0.0
ORDER_FILE = Path(__file__).parent / "user_order.json"

def load_zones() -> dict:
    global _zones_cache, _zones_mtime
    path = Path(__file__).parent / "buy_zones.csv"
    try:
        mtime = path.stat().st_mtime
        if mtime != _zones_mtime:
            df = pd.read_csv(path)
            result = {}
            for _, r in df.iterrows():
                try:
                    low  = float(r["low"])  if not pd.isna(r["low"])  else 0.0
                    high = float(r["high"]) if not pd.isna(r["high"]) else 0.0
                except (ValueError, TypeError):
                    low, high = 0.0, 0.0
                result[r["symbol"]] = (low, high)
            _zones_cache = result
            _zones_mtime = mtime
    except Exception:
        pass
    return _zones_cache


def safe(val, decimals=2):
    if val is None:
        return None
    try:
        v = float(val)
        return None if math.isnan(v) or math.isinf(v) else round(v, decimals)
    except Exception:
        return None


@app.route("/api/zones")
def get_zones():
    zones = load_zones()
    return jsonify([{"symbol": s, "low": low, "high": high}
                    for s, (low, high) in zones.items()])


_VALID_SYMBOL = re.compile(r"^[A-Z]{1,6}$")


def _fetch_new_tickers_with_retry(symbols: list[str]):
    """Run ratings/fetch.py for newly-added tickers, then retry once (after a
    short pause) any symbol that specifically timed out — Ratings' page
    occasionally loads slowly, unrelated to whether the ticker has real data.
    A ticker that comes back "Empty extract" (no Ratings Rank exists at all,
    e.g. an ETF) is not retried — that's not a timing problem, retrying won't
    change it. Runs in a background thread; never blocks the /save request."""
    base   = Path(__file__).parent
    python = sys.executable

    def _run(syms):
        try:
            r = subprocess.run(
                [python, str(base / "ratings" / "fetch.py"), *syms],
                cwd=str(base), capture_output=True, text=True, timeout=120,
            )
            return r.stdout
        except Exception:
            return ""

    output = _run(symbols)
    timed_out = [s for s in symbols if f"{s:<6}  ✗ Timeout" in output]
    if timed_out:
        _time.sleep(20)
        _run(timed_out)


@app.route("/api/zones/save", methods=["POST"])
def save_zones():
    global _zones_mtime
    from flask import request
    rows = request.get_json()
    if not rows:
        return jsonify({"ok": False, "error": "No data"}), 400
    try:
        csv_path = Path(__file__).parent / "buy_zones.csv"

        old_symbols = set()
        if csv_path.exists():
            try:
                old_symbols = set(pd.read_csv(csv_path)["symbol"].str.upper())
            except Exception:
                pass

        tmp_path = csv_path.with_suffix(".tmp")
        new_zones = {}  # sym -> (low, high)
        with open(tmp_path, "w") as f:
            f.write("symbol,low,high\n")
            for r in rows:
                sym  = str(r["symbol"]).strip().upper()
                low  = float(r.get("low") or 0)
                high = float(r.get("high") or 0)
                if not _VALID_SYMBOL.match(sym):
                    return jsonify({"ok": False, "error": f"Invalid symbol: {sym}"}), 400
                f.write(f"{sym},{low},{high}\n")
                new_zones[sym] = (low, high)
        tmp_path.replace(csv_path)  # atomic rename
        _zones_mtime = 0.0  # force reload on next load_zones() call

        # New tickers otherwise wait for the next daily 08:00 launchd run to get
        # Ratings data (up to 24h blank). Trigger it now in the background so rank/
        # scores land within a minute or two instead. Runs in its own thread (not
        # Popen-and-forget) so a single "✗ Timeout" — Ratings occasionally loads
        # slowly, unrelated to whether the ticker actually has data — gets one
        # automatic retry instead of silently waiting for tomorrow's cron.
        added_symbols = set(new_zones) - old_symbols
        if added_symbols:
            threading.Thread(target=_fetch_new_tickers_with_retry, args=(sorted(added_symbols),), daemon=True).start()

        with _cache_lock:
            # Remove deleted tickers
            for sym in list(_cache.keys()):
                if sym not in new_zones:
                    del _cache[sym]
            # Update buy zones immediately so /api/data returns fresh values
            for sym, (low, high) in new_zones.items():
                if sym in _cache:
                    has_zone = low > 0 and high > 0
                    price = _cache[sym].get("price") or 0
                    _cache[sym]["buy_low"]    = low
                    _cache[sym]["buy_high"]   = high
                    _cache[sym]["in_zone"]    = has_zone and low <= price <= high
                    _cache[sym]["below_zone"] = has_zone and price < low
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/order")
def get_order_api():
    import json as _json
    try:
        if ORDER_FILE.exists():
            return jsonify({"order": _json.loads(ORDER_FILE.read_text())})
    except Exception:
        pass
    return jsonify({"order": []})

@app.route("/api/order/save", methods=["POST"])
def save_order_api():
    import json as _json
    try:
        data = request.get_json() or {}
        order = data.get("order", [])
        if isinstance(order, list):
            ORDER_FILE.write_text(_json.dumps(order))
            return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": False}), 400


def _build_empty(sym, zones):
    low, high = zones.get(sym, (0, 0))
    return {
        "symbol": sym, "price": None, "change": None, "change_pct": None,
        "pre_price": None, "pre_chg_pct": None,
        "post_price": None, "post_chg_pct": None,
        "ratings_rank": None, "value": None, "growth": None,
        "momentum": None, "vgm": None,
        "buy_low": low, "buy_high": high,
        "in_zone": False, "below_zone": False, "chart": [],
    }


def _refresh_prices():
    """Fetch current quotes via Yahoo's v7/finance/quote batch endpoint — one HTTP
    call for every ticker, same fields (marketState, preMarketPrice, postMarketPrice,
    regularMarketPrice) finance.yahoo.com itself uses. This must match what the user
    sees on Yahoo Finance, not a derived/delayed approximation from fast_info."""
    global _last_price_update
    zones   = load_zones()
    symbols = list(zones.keys())
    if not symbols:
        return

    quotes = {}
    try:
        session = yf.Ticker(symbols[0])._data
        resp = session.get(
            "https://query1.finance.yahoo.com/v7/finance/quote",
            params={"symbols": ",".join(symbols)},
        )
        for r in resp.json().get("quoteResponse", {}).get("result", []):
            sym = r.get("symbol")
            if sym:
                quotes[sym] = r
    except Exception:
        pass

    with _cache_lock:
        for sym in symbols:
            if sym not in _cache:
                _cache[sym] = _build_empty(sym, zones)
            q = quotes.get(sym)
            if not q:
                continue

            state      = q.get("marketState")
            reg_price  = safe(q.get("regularMarketPrice"))
            reg_change = safe(q.get("regularMarketChange"))
            reg_chg    = safe(q.get("regularMarketChangePercent"))
            pre_price  = safe(q.get("preMarketPrice"))
            pre_change = safe(q.get("preMarketChange"))
            pre_chg    = safe(q.get("preMarketChangePercent"))
            post_price = safe(q.get("postMarketPrice"))
            post_change = safe(q.get("postMarketChange"))
            post_chg    = safe(q.get("postMarketChangePercent"))

            # Use Yahoo's own paired change/change_pct for whichever session is
            # live, so the two numbers never disagree in sign (each pair shares
            # the same baseline internally — mixing baselines across fields does not).
            if state == "PRE" and pre_price is not None:
                price, change, chg_pct = pre_price, pre_change, pre_chg
            elif state in ("POST", "POSTPOST") and post_price is not None:
                price, change, chg_pct = post_price, post_change, post_chg
            else:
                price, change, chg_pct = reg_price, reg_change, reg_chg

            if price is None:
                continue

            low, high = zones[sym]
            has_zone  = low > 0 and high > 0
            _cache[sym].update({
                "price":        price,
                "change":       change,
                "change_pct":   chg_pct,
                "in_zone":      has_zone and low <= price <= high,
                "below_zone":   has_zone and price < low,
                "buy_low":      low,
                "buy_high":     high,
                "pre_price":    pre_price,
                "pre_chg_pct":  pre_chg,
                "post_price":   post_price,
                "post_chg_pct": post_chg,
            })
    _last_price_update = _time.time()


def _refresh_full():
    """Build the intraday sparkline chart and refresh Ratings scores. Live price and
    pre/post-market figures come from _refresh_prices() (Yahoo's quote endpoint) —
    this function no longer computes them, to avoid two sources of truth drifting
    apart."""
    global _last_full_update
    zones   = load_zones()
    symbols = list(zones.keys())

    # Ensure all symbols exist in cache
    with _cache_lock:
        for sym in symbols:
            if sym not in _cache:
                _cache[sym] = _build_empty(sym, zones)
        # Update buy zones in case CSV changed
        for sym in symbols:
            low, high = zones[sym]
            _cache[sym]["buy_low"]  = low
            _cache[sym]["buy_high"] = high

    # Intraday chart — period=5d so there's data right after a fresh restart
    try:
        df5 = yf.download(" ".join(symbols), period="5d", interval="5m",
                          prepost=True, progress=False, auto_adjust=True)
        close5 = df5["Close"]
        now     = pd.Timestamp.now(tz=ET)
        m_open  = now.replace(hour=9,  minute=30, second=0, microsecond=0)
        m_close = now.replace(hour=16, minute=0,  second=0, microsecond=0)
        if close5.index.tz is None:
            close5.index = close5.index.tz_localize("America/New_York")
        else:
            close5.index = close5.index.tz_convert("America/New_York")
        with _cache_lock:
            for sym in symbols:
                try:
                    series = close5[sym].dropna() if sym in close5.columns else pd.Series(dtype=float)
                    if series.empty:
                        continue
                    today_midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
                    pre     = series[(series.index >= today_midnight) & (series.index < m_open)]
                    regular = series[(series.index >= m_open) & (series.index <= m_close)]

                    # Chart: regular session if available, else pre-market bars
                    chart_src = regular if not regular.empty else pre
                    _cache[sym]["chart"] = [safe(v) for v in chart_src.values if safe(v) is not None]
                except Exception:
                    pass
    except Exception:
        pass

    # Ratings
    try:
        ratings_db.init()
        with _cache_lock:
            for sym in symbols:
                row = ratings_db.get_symbol(sym)
                if row and row.get("ratings_rank"):
                    _cache[sym].update({
                        "ratings_rank": row.get("ratings_rank"),
                        "value":      row.get("value_score"),
                        "growth":     row.get("growth_score"),
                        "momentum":   row.get("momentum_score"),
                        "vgm":        row.get("vgm_score"),
                    })
    except Exception:
        pass

    _last_full_update = _time.time()


_full_lock = threading.Lock()

def _try_refresh_full():
    """Run _refresh_full() in its own thread — never blocks the price loop."""
    if _full_lock.acquire(blocking=False):
        def _run():
            try:
                _refresh_full()
            finally:
                _full_lock.release()
        threading.Thread(target=_run, daemon=True).start()

def _background_loop():
    """Background thread — prices every 8s, full data every 5 min."""
    _refresh_prices()
    _try_refresh_full()
    while True:
        _time.sleep(PRICE_INTERVAL)
        try:
            _refresh_prices()
        except Exception:
            pass
        if _time.time() - _last_full_update >= FULL_INTERVAL:
            _try_refresh_full()


# Start background thread
_bg = threading.Thread(target=_background_loop, daemon=True)
_bg.start()


@app.route("/api/prices")
def get_prices():
    import datetime as _dt
    with _cache_lock:
        result = {sym: {
            "price":      d["price"],
            "change":     d["change"],
            "change_pct": d["change_pct"],
            "in_zone":    d["in_zone"],
            "below_zone": d["below_zone"],
        } for sym, d in _cache.items()}
    refreshed = _dt.datetime.fromtimestamp(_last_price_update).strftime("%H:%M:%S") if _last_price_update else "—"
    result["__meta__"] = {"refreshed_at": refreshed}
    return jsonify(result)


@app.route("/api/data")
def get_data():
    with _cache_lock:
        result = {sym: dict(d) for sym, d in _cache.items()}
    return jsonify(result)


TEMPLATE = """<!DOCTYPE html>
<html>
<head>
<title>the user — Trading Dashboard</title>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: #0a0a0a; color: #ddd; font-family: 'SF Mono', monospace; font-size: 12px; }
  header { padding: 10px 16px; display: flex; align-items: center; gap: 16px; border-bottom: 1px solid #1e1e1e; }
  header h1 { color: #4af; font-size: 13px; font-weight: 600; letter-spacing: .02em; }
  .status { font-size: 11px; color: #555; display: flex; align-items: center; gap: 6px; margin-left: auto; }
  .btn-edit { padding: 5px 12px; background: #1a2a1a; color: #5f5; border: 1px solid #2a4a2a;
              border-radius: 4px; font-size: 11px; cursor: pointer; font-family: inherit; }
  .btn-edit:hover { background: #223a22; }
  /* Modal */
  .overlay { display:none; position:fixed; inset:0; background:rgba(0,0,0,.75); z-index:100; align-items:center; justify-content:center; }
  .overlay.open { display:flex; }
  .modal { background:#111; border:1px solid #2a2a2a; border-radius:8px; width:480px; max-height:80vh;
           display:flex; flex-direction:column; overflow:hidden; }
  .modal-head { padding:14px 18px; border-bottom:1px solid #1e1e1e; display:flex; align-items:center; gap:10px; }
  .modal-head h2 { color:#aaa; font-size:12px; font-weight:600; letter-spacing:.05em; text-transform:uppercase; flex:1; }
  .modal-body { overflow-y:auto; padding:12px 18px; flex:1; }
  .modal-foot { padding:12px 18px; border-top:1px solid #1e1e1e; display:flex; gap:8px; justify-content:flex-end; }
  .zone-table { width:100%; border-collapse:collapse; }
  .zone-table th { color:#555; font-size:10px; text-transform:uppercase; padding:4px 6px; text-align:left; border-bottom:1px solid #1e1e1e; }
  .zone-table td { padding:3px 4px; }
  .zone-table input { background:#0a0a0a; border:1px solid #222; border-radius:3px; color:#ccc;
                      font-family:inherit; font-size:12px; padding:4px 6px; width:100%; }
  .zone-table input:focus { outline:none; border-color:#4af; }
  .zone-table input.sym-input { text-transform:uppercase; }
  .btn-del { background:none; border:none; color:#444; cursor:pointer; font-size:14px; padding:2px 6px; }
  .btn-del:hover { color:#f55; }
  .btn-add { background:#0a180a; border:1px solid #1a3a1a; color:#5f5; border-radius:4px;
             padding:6px 12px; font-size:11px; cursor:pointer; font-family:inherit; width:100%; margin-top:8px; }
  .btn-add:hover { background:#102010; }
  .btn-save   { padding:7px 18px; background:#1a3a1a; color:#5f5; border:1px solid #2a5a2a;
                border-radius:4px; font-size:12px; cursor:pointer; font-family:inherit; }
  .btn-save:hover { background:#224422; }
  .btn-cancel { padding:7px 14px; background:none; color:#555; border:1px solid #222;
                border-radius:4px; font-size:12px; cursor:pointer; font-family:inherit; }
  .btn-cancel:hover { color:#aaa; border-color:#444; }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: #333; flex-shrink: 0; }
  .dot.live { background: #4f4; animation: pulse 2s infinite; }
  .dot.err  { background: #f44; }
  @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.4} }
  .banner { padding: 5px 16px; background: #071d07; color: #5f5; font-size: 11px;
            border-bottom: 1px solid #1a3a1a; display: none; }
  .wrap { overflow-x: auto; overflow-y: auto; height: calc(100vh - 60px); -webkit-overflow-scrolling: touch; }
  table { width: 100%; border-collapse: collapse; white-space: nowrap; }
  thead th {
    padding: 7px 10px; text-align: right; color: #aaa; font-size: 10px;
    font-weight: 600; letter-spacing: .06em; text-transform: uppercase;
    border-bottom: 1px solid #1e1e1e; position: sticky; top: 0;
    background: #0d0d0d; z-index: 1;
  }
  thead th:first-child { text-align: left; padding-left: 4px; width: 30px; }
  thead th:nth-child(2) { text-align: left; padding-left: 6px; }
  thead th:last-child { text-align: left; padding-left: 8px; }
  /* Group separators */
  thead th.grp, td.grp { border-left: 1px solid #1e2e1e; }
  tbody tr { border-bottom: 1px solid #111; cursor: grab; user-select: none; }
  tbody tr:active { cursor: grabbing; }
  tbody tr:hover td { background: #141414; }
  tbody tr.zone td { background: #061a06; }
  tbody tr.zone:hover td { background: #082208; }
  tbody tr.dragging { opacity: 0.35; }
  tbody tr.drag-over { border-top: 2px solid #4af; }
  .btn-move { background:none; border:none; color:#555; cursor:pointer; font-size:13px; padding:1px 4px; line-height:1; }
  .btn-move:hover { color:#4af; }
  td { padding: 6px 10px; text-align: right; color: #aaa; vertical-align: middle; }
  td:first-child { text-align: left; padding: 2px 4px; width: 30px; }
  td:nth-child(2) { text-align: left; padding-left: 6px; }
  .sym  { font-weight: 700; color: #5bf; font-size: 12px; }
  .sym-link { text-decoration: none; }
  .sym-link:hover .sym { color: #9df; text-decoration: underline; }
  .dot-z { display: inline-block; width: 6px; height: 6px; border-radius: 50%;
            background: #4f4; margin-left: 5px; vertical-align: middle; }
  .up   { color: #4f4; }
  .dn   { color: #f55; }
  .na   { color: #2a2a2a; }
  .r1   { color: #4f4; font-weight: 700; }
  .r2   { color: #8f8; }
  .r3   { color: #888; }
  .r4   { color: #f94; }
  .r5   { color: #f55; }
  .buy  { color: #aaa; font-size: 11px; }
  .flash-up { animation: fup .6s ease-out; }
  .flash-dn { animation: fdn .6s ease-out; }
  @keyframes fup { 0%{background:#1a3a1a} 100%{background:transparent} }
  @keyframes fdn { 0%{background:#3a1a1a} 100%{background:transparent} }
  .tab-btn { padding:5px 14px; background:none; color:#555; border:1px solid #222;
             border-radius:4px; font-size:11px; cursor:pointer; font-family:inherit; }
  .tab-btn.active { background:#1a2a3a; color:#4af; border-color:#2a3a5a; }
  .chat-wrap { display:none; height:calc(100vh - 62px); flex-direction:column; }
  .chat-wrap.active { display:flex; }
  .chat-msgs { flex:1; overflow-y:auto; padding:16px; display:flex; flex-direction:column; gap:10px; }
  .msg { max-width:85%; padding:10px 14px; border-radius:8px; font-size:12px; line-height:1.6; }
  .msg.user { align-self:flex-end; background:#1a2a1a; color:#ccc; border:1px solid #2a3a2a; }
  .msg.bot  { align-self:flex-start; background:#111; color:#ccc; border:1px solid #1e1e1e; white-space:pre-wrap; }
  .msg.loading { color:#444; }
  .chat-bar { display:flex; gap:8px; padding:12px 16px; border-top:1px solid #1e1e1e; }
  .chat-in { flex:1; background:#0a0a0a; border:1px solid #222; border-radius:6px; color:#ddd;
             font-family:'SF Mono',monospace; font-size:12px; padding:10px 12px; resize:none; height:42px; }
  .chat-in:focus { outline:none; border-color:#4af; }
  .chat-in::placeholder { color: #333; font-style: italic; }
  .chat-go { padding:10px 18px; background:#1a2a3a; color:#4af; border:1px solid #2a3a5a;
             border-radius:6px; font-size:12px; cursor:pointer; font-family:inherit; }
  .chat-go:hover { background:#1f3347; }
  .svc-wrap { display:none; padding:16px 20px; max-width:1000px; }
  .svc-section { margin-bottom:28px; }
  .svc-section h3 { color:#4af; font-size:13px; text-transform:uppercase; letter-spacing:1px;
                      border-bottom:1px solid #222; padding-bottom:6px; margin-bottom:12px; }
  .svc-post-title { font-size:14px; color:#eee; font-weight:600; }
  .svc-post-date  { color:#666; font-size:11px; margin-bottom:10px; }
  .svc-post-body  { white-space:pre-wrap; line-height:1.6; color:#bbb; font-size:12px; }
  .svc-recent { margin-top:14px; font-size:11px; color:#888; }
  .svc-recent div { padding:3px 0; }
  .svc-recent span { color:#555; margin-right:8px; }
  .svc-table { width:100%; border-collapse:collapse; font-size:12px; }
  .svc-table th { text-align:left; color:#666; font-weight:500; font-size:10px;
                    text-transform:uppercase; padding:4px 8px; border-bottom:1px solid #222; }
  .svc-table td { padding:5px 8px; border-bottom:1px solid #161616; }
  .svc-refresh { float:right; padding:5px 12px; background:none; color:#4af; border:1px solid #2a3a5a;
                   border-radius:4px; font-size:11px; cursor:pointer; font-family:inherit; }
  .svc-loading { color:#555; padding:20px; }
  .svc-study-btn { display:inline-block; padding:10px 20px; background:#1a2a3a; color:#4af;
                    border:1px solid #2a3a5a; border-radius:6px; font-size:13px; font-weight:600;
                    text-decoration:none; letter-spacing:.3px; }
  .svc-study-btn:hover { background:#22364a; border-color:#3a5a8a; }
  .svc-study-note { color:#666; font-size:11px; margin-top:8px; max-width:640px; }
</style>
</head>
<body>
<header>
  <h1>HOME TRADING DASHBOARD</h1>
  <button class="tab-btn active" id="tab-dash" onclick="switchTab('dash')">Dashboard</button>
  <button class="tab-btn" id="tab-chat" onclick="switchTab('chat')">Chat</button>
  <button class="tab-btn" id="tab-svc" onclick="switchTab('svc')">the analyst</button>
  <button class="btn-edit" onclick="openEditor()">✎ Edit Tickers</button>
  <div class="status">
    <span class="dot" id="dot"></span>
    <span id="st">Loading...</span>
  </div>
</header>

<!-- Edit Tickers Modal -->
<div class="overlay" id="overlay">
  <div class="modal">
    <div class="modal-head">
      <h2>Edit Tickers &amp; Buy Ranges</h2>
      <button class="btn-cancel" onclick="closeEditor()">✕</button>
    </div>
    <div class="modal-body">
      <table class="zone-table">
        <thead><tr><th>Symbol</th><th>Low $</th><th>High $</th><th></th></tr></thead>
        <tbody id="zone-body"></tbody>
      </table>
      <button class="btn-add" onclick="addRow()">+ Add Ticker</button>
    </div>
    <div class="modal-foot">
      <button class="btn-cancel" onclick="closeEditor()">Cancel</button>
      <button class="btn-save" onclick="saveZones()">💾 Save</button>
    </div>
  </div>
</div>
<div class="banner" id="banner"></div>
<div class="chat-wrap" id="chat-wrap">
  <div class="chat-msgs" id="chat-msgs"></div>
  <div class="chat-bar">
    <textarea class="chat-in" id="chat-in" placeholder="report NVDA  |  ratings NVDA  |  flights Warsaw to London Aug 15  |  community recent  |  email meeting Jan Warsaw" onkeydown="chatKey(event)"></textarea>
    <button class="chat-go" onclick="sendChat()">Send</button>
  </div>
</div>
<div class="svc-wrap" id="svc-wrap">
  <button class="svc-refresh" onclick="loadSvc(true)">↻ Refresh</button>
  <div class="svc-section" id="svc-study">
    <h3>Pattern &amp; Returns Study</h3>
    <a href="/svc-patterns-report" target="_blank" rel="noopener" class="svc-study-btn">Open the Final Report&nbsp;&nbsp;›</a>
    <div class="svc-study-note">Full analysis of the analyst's 10-year track record — patterns, real-copier returns, and his actual position sizing. Opens in a new tab.</div>
  </div>
  <div id="svc-body"><div class="svc-loading">Loading…</div></div>
  <div id="svc-history-section"><div class="svc-loading">Loading trade history…</div></div>
</div>
<div class="wrap" id="dash-wrap">
<table>
<thead><tr>
  <th></th>
  <th>Symbol</th>
  <th>Buy Range</th>
  <th>Last</th>
  <th>Chg %</th>
  <th class="grp">Ratings</th>
  <th>Val</th>
  <th>Grw</th>
  <th>Mom</th>
  <th>VGM</th>
  <th class="grp">Pre %</th>
  <th>Pre $</th>
  <th>Post %</th>
  <th>Post $</th>
  <th class="grp">Chart</th>
</tr></thead>
<tbody id="tbody"></tbody>
</table>
</div>

<script>
// ── State ─────────────────────────────────────────────────────────────────────
const state = {};        // symbol → full row data
let   customOrder = null; // null = alphabetical, array = user drag order

function getOrder() {
  if (customOrder) {
    // Keep only symbols present in state, add new ones at end
    const known = new Set(customOrder);
    const extra = Object.keys(state).filter(s => !known.has(s)).sort();
    return [...customOrder.filter(s => state[s]), ...extra];
  }
  return Object.keys(state).sort();
}

function saveOrder(order) {
  customOrder = order;
  try { localStorage.setItem('user-order', JSON.stringify(order)); } catch(e) {}
  fetch('/api/order/save', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({order})
  }).catch(() => {});
}

function loadOrder() {
  // Read localStorage immediately (fast, works offline)
  let localOrder = null;
  try {
    const s = localStorage.getItem('user-order');
    if (s) { localOrder = JSON.parse(s); customOrder = localOrder; }
  } catch(e) {}
  // Then sync from server (survives Safari privacy clears + works on iPhone)
  return fetch('/api/order')
    .then(r => r.json())
    .then(data => {
      if (data.order && data.order.length) {
        customOrder = data.order;
        try { localStorage.setItem('user-order', JSON.stringify(customOrder)); } catch(e) {}
      } else if (localOrder && localOrder.length) {
        // Server lost the order (e.g. wiped by old bug) but localStorage has it — restore
        fetch('/api/order/save', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({order: localOrder})
        }).catch(() => {});
      }
    })
    .catch(() => {});
}

// ── Formatters ────────────────────────────────────────────────────────────────
const NA = '<span class="na">—</span>';

function fP(v, pre='$') {
  return v == null ? NA : pre + v.toFixed(2);
}
function fChg(v) {
  if (v == null) return NA;
  const cls  = v > 0 ? 'up' : v < 0 ? 'dn' : '';
  const sign = v > 0 ? '+' : '';
  return `<span class="${cls}">${sign}${v.toFixed(2)}</span>`;
}
function fPct(v) {
  if (v == null) return NA;
  const cls  = v > 0 ? 'up' : v < 0 ? 'dn' : '';
  const sign = v > 0 ? '+' : '';
  return `<span class="${cls}">${sign}${v.toFixed(2)}%</span>`;
}
function fRank(v) {
  if (v == null) return NA;
  return `<span class="r${v}">${v}</span>`;
}
function fScore(v) {
  if (v == null) return NA;
  const colors = {A:'#4f4',B:'#8f8',C:'#aaa',D:'#f94',E:'#f66',F:'#f44'};
  return `<span style="color:${colors[v]||'#aaa'};font-weight:600">${v}</span>`;
}
function sparkline(data, w=120, h=36) {
  if (!data || data.length < 2) return NA;
  const mn = Math.min(...data), mx = Math.max(...data), rng = mx - mn || 1;
  const color = data[data.length-1] >= data[0] ? '#4f4' : '#f55';
  const pts = data.map((v,i) => {
    const x = (i/(data.length-1))*w;
    const y = h - ((v-mn)/rng)*(h-4) - 2;
    return x.toFixed(1)+','+y.toFixed(1);
  }).join(' ');
  return `<svg width="${w}" height="${h}" style="display:block"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.5" stroke-linejoin="round"/></svg>`;
}

// ── Row builder ───────────────────────────────────────────────────────────────
function symCell(sym, inZone, belowZone) {
  const dot  = '<span class="dot-z"></span>';
  const dots = inZone ? dot : belowZone ? dot + dot : '';
  return `<a href="https://finance.yahoo.com/quote/${sym}" target="_blank" rel="noopener" class="sym-link"><span class="sym">${sym}</span></a>${dots}`;
}

function moveRow(sym, dir) {
  const order = getOrder();
  const i = order.indexOf(sym);
  const j = i + dir;
  if (j < 0 || j >= order.length) return;
  order.splice(i, 1);
  order.splice(j, 0, sym);
  saveOrder(order);
  renderTable();
}

function buildRow(d) {
  const s = d.symbol, z = d.in_zone;
  return `<tr class="${z?'zone':''}" id="r-${s}" draggable="true" data-sym="${s}">
    <td style="white-space:nowrap;padding:2px 4px">
      <span class="drag-handle" data-sym="${s}" style="cursor:grab;touch-action:none;user-select:none;padding:0 6px 0 2px;color:#444;font-size:14px">⠿</span>
      <button class="btn-move" onclick="moveRow('${s}',-1)">▲</button>
      <button class="btn-move" onclick="moveRow('${s}',1)">▼</button>
    </td>
    <td id="s-${s}">${symCell(s, d.in_zone, d.below_zone)}</td>
    <td id="br-${s}" class="buy">${(d.buy_low===0&&d.buy_high===0)?'—':'$'+d.buy_low.toFixed(2)+'–$'+d.buy_high.toFixed(2)}</td>
    <td id="p-${s}">${fP(d.price)}</td>
    <td id="cp-${s}">${fPct(d.change_pct)}</td>
    <td id="zr-${s}" class="grp">${fRank(d.ratings_rank)}</td>
    <td id="zv-${s}">${fScore(d.value)}</td>
    <td id="zg-${s}">${fScore(d.growth)}</td>
    <td id="zm-${s}">${fScore(d.momentum)}</td>
    <td id="zvgm-${s}">${fScore(d.vgm)}</td>
    <td id="prepct-${s}" class="grp">${fPct(d.pre_chg_pct)}</td>
    <td id="prep-${s}">${fP(d.pre_price)}</td>
    <td id="postpct-${s}">${fPct(d.post_chg_pct)}</td>
    <td id="postp-${s}">${fP(d.post_price)}</td>
    <td id="chart-${s}" class="grp">${sparkline(d.chart)}</td>
  </tr>`;
}

function updateRowCells(d) {
  const s = d.symbol;
  const set = (id, html) => { const el = document.getElementById(id); if (el) el.innerHTML = html; };
  const zrEl = document.getElementById('zr-'+s); if(zrEl){zrEl.innerHTML=fRank(d.ratings_rank); zrEl.className='grp';}
  const prpEl = document.getElementById('prepct-'+s); if(prpEl) prpEl.className='grp';
  const chEl = document.getElementById('chart-'+s); if(chEl) chEl.className='grp';
  set('zv-'+s,      fScore(d.value));
  set('zg-'+s,      fScore(d.growth));
  set('zm-'+s,      fScore(d.momentum));
  set('zvgm-'+s,    fScore(d.vgm));
  set('prepct-'+s,  fPct(d.pre_chg_pct));
  set('prep-'+s,    fP(d.pre_price));
  set('postpct-'+s, fPct(d.post_chg_pct));
  set('postp-'+s,   fP(d.post_price));
  set('chart-'+s,   sparkline(d.chart));
  set('br-'+s,      (d.buy_low===0&&d.buy_high===0)?'—':'$'+d.buy_low.toFixed(2)+'–$'+d.buy_high.toFixed(2));
}

function updateBanner() {
  const zones  = Object.values(state).filter(d => d.in_zone);
  const banner = document.getElementById('banner');
  if (zones.length) {
    banner.style.display = 'block';
    banner.textContent   = '● IN BUY ZONE: ' + zones.map(d=>d.symbol).join('  ·  ');
  } else {
    banner.style.display = 'none';
  }
}

// ── Render table in current order ────────────────────────────────────────────
function renderTable() {
  const tbody = document.getElementById('tbody');
  tbody.innerHTML = getOrder().map(sym => state[sym] ? buildRow(state[sym]) : '').join('');
  initDrag();
  updateBanner();
}

// ── Drag & drop (mouse + touch) ──────────────────────────────────────────────
let dragSrc = null;

function doReorder(srcSym, tgtSym) {
  if (!srcSym || srcSym === tgtSym) return;
  const order = getOrder();
  const fi = order.indexOf(srcSym), ti = order.indexOf(tgtSym);
  if (fi < 0 || ti < 0) return;
  order.splice(fi, 1);
  order.splice(ti, 0, srcSym);
  saveOrder(order);
  renderTable();
}

function rowAtY(y) {
  for (const row of document.querySelectorAll('#tbody tr')) {
    const r = row.getBoundingClientRect();
    if (y >= r.top && y <= r.bottom) return row.dataset.sym;
  }
  return null;
}

function initDrag() {
  document.querySelectorAll('#tbody tr').forEach(row => {
    // ── Mouse drag ──────────────────────────────────────────────────
    row.addEventListener('dragstart', e => {
      dragSrc = row.dataset.sym;
      row.classList.add('dragging');
      e.dataTransfer.effectAllowed = 'move';
    });
    row.addEventListener('dragend', () => {
      row.classList.remove('dragging');
      document.querySelectorAll('#tbody tr').forEach(r => r.classList.remove('drag-over'));
    });
    row.addEventListener('dragover', e => {
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
      document.querySelectorAll('#tbody tr').forEach(r => r.classList.remove('drag-over'));
      row.classList.add('drag-over');
    });
    row.addEventListener('drop', e => {
      e.preventDefault();
      doReorder(dragSrc, row.dataset.sym);
    });

    // ── Touch drag (via handle — required for iPad Safari) ──────────
    const handle = row.querySelector('.drag-handle');
    if (handle) {
      handle.addEventListener('touchstart', e => {
        e.preventDefault();
        dragSrc = row.dataset.sym;
        row.classList.add('dragging');
      }, {passive: false});

      handle.addEventListener('touchmove', e => {
        e.preventDefault();
        const touch = e.touches[0];
        document.querySelectorAll('#tbody tr').forEach(r => r.classList.remove('drag-over'));
        const tgtSym = rowAtY(touch.clientY);
        if (tgtSym && tgtSym !== dragSrc) {
          const tgtRow = document.querySelector(`#tbody tr[data-sym="${tgtSym}"]`);
          if (tgtRow) tgtRow.classList.add('drag-over');
        }
      }, {passive: false});

      handle.addEventListener('touchend', e => {
        e.preventDefault();
        row.classList.remove('dragging');
        document.querySelectorAll('#tbody tr').forEach(r => r.classList.remove('drag-over'));
        const touch = e.changedTouches[0];
        const tgtSym = rowAtY(touch.clientY);
        doReorder(dragSrc, tgtSym);
        dragSrc = null;
      }, {passive: false});
    }
  });
}

// ── Full load (initial + every 2 min) ────────────────────────────────────────
let tableBuilt = false;

function loadFull() {
  fetch('/api/data')
    .then(r => r.json())
    .then(data => {
      const prevSyms = new Set(Object.keys(state));
      const newSyms  = new Set(Object.keys(data));
      Object.assign(state, data);

      const tickersChanged = prevSyms.size !== newSyms.size ||
        [...newSyms].some(s => !prevSyms.has(s)) ||
        [...prevSyms].some(s => !newSyms.has(s));

      if (!tableBuilt || tickersChanged) {
        renderTable();
        tableBuilt = true;
      } else {
        // Update slow cells in-place — table stays stable, no flicker
        for (const d of Object.values(data)) updateRowCells(d);
        updateBanner();
      }
      setStatus('live', 'Updated ' + new Date().toLocaleTimeString());
    })
    .catch(() => setStatus('err', 'Full load error'));
}

// ── Price-only update (every 10 s) ───────────────────────────────────────────
function loadPrices() {
  fetch('/api/prices')
    .then(r => r.json())
    .then(prices => {
      const meta = prices['__meta__'] || {};
      let changed = false;
      for (const [sym, p] of Object.entries(prices)) {
        if (sym === '__meta__') continue;
        if (!state[sym]) continue;
        const prev = state[sym].price;
        Object.assign(state[sym], p);

        // Update cells in-place
        const pCell  = document.getElementById('p-' + sym);
        const cpCell = document.getElementById('cp-' + sym);
        if (!pCell) continue;

        pCell.innerHTML  = fP(p.price);
        cpCell.innerHTML = fPct(p.change_pct);

        // Flash row on price change
        if (prev !== null && p.price !== null && prev !== p.price) {
          const row = document.getElementById('r-' + sym);
          if (row) {
            const cls = p.price > prev ? 'flash-up' : 'flash-dn';
            row.classList.remove('flash-up', 'flash-dn');
            void row.offsetWidth; // reflow
            row.classList.add(cls);
          }
          changed = true;
        }

        // Update zone styling + symbol dots
        const row   = document.getElementById('r-' + sym);
        const sCell = document.getElementById('s-' + sym);
        if (row)   row.className    = p.in_zone ? 'zone' : '';
        if (sCell) sCell.innerHTML  = symCell(sym, p.in_zone, p.below_zone);
      }
      if (changed) updateBanner();
      const srv = meta.refreshed_at || '—';
      setStatus('live', 'Server ' + srv + ' · Poll ' + new Date().toLocaleTimeString());
    })
    .catch(() => setStatus('err', 'Price error'));
}

function setStatus(state, msg) {
  document.getElementById('dot').className = 'dot ' + state;
  document.getElementById('st').textContent = msg;
}

// ── Ticker Editor ─────────────────────────────────────────────────────────────
function openEditor() {
  fetch('/api/zones')
    .then(r => r.json())
    .then(zones => {
      const tbody = document.getElementById('zone-body');
      tbody.innerHTML = zones.map(z => rowHtml(z.symbol, z.low, z.high)).join('');
      document.getElementById('overlay').classList.add('open');
    });
}

function closeEditor() {
  document.getElementById('overlay').classList.remove('open');
}

function rowHtml(sym='', low='', high='') {
  return `<tr>
    <td><input class="sym-input" value="${sym}" placeholder="NVDA" maxlength="6"></td>
    <td><input type="number" value="${low}" placeholder="195" step="0.01"></td>
    <td><input type="number" value="${high}" placeholder="210" step="0.01"></td>
    <td><button class="btn-del" onclick="this.closest('tr').remove()">✕</button></td>
  </tr>`;
}

function addRow() {
  const tmp = document.createElement('tbody');
  tmp.innerHTML = rowHtml();
  document.getElementById('zone-body').appendChild(tmp.firstElementChild);
}

function saveZones() {
  const rows = [];
  document.querySelectorAll('#zone-body tr').forEach(tr => {
    const inputs = tr.querySelectorAll('input');
    const sym  = inputs[0].value.trim().toUpperCase();
    if (!sym) return;
    let low  = parseFloat(inputs[1].value);
    let high = parseFloat(inputs[2].value);
    if (isNaN(low))  low  = 0;
    if (isNaN(high)) high = 0;
    if (low > high) [low, high] = [high, low]; // auto-fix inverted
    rows.push({symbol: sym, low, high});
  });
  if (!rows.length) { alert('No valid tickers to save.'); return; }

  fetch('/api/zones/save', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(rows),
  })
  .then(r => r.json())
  .then(res => {
    if (res.ok) {
      closeEditor();
      // Preserve order: keep existing positions, append new tickers at end, drop removed ones
      const newSyms = rows.map(r => r.symbol);
      const newSymSet = new Set(newSyms);
      const prevOrder = customOrder && customOrder.length ? customOrder : Object.keys(state).sort();
      const kept  = prevOrder.filter(s => newSymSet.has(s));
      const added = newSyms.filter(s => !kept.includes(s));
      saveOrder([...kept, ...added]);
      loadFull();
    } else {
      alert('Error saving: ' + res.error);
    }
  })
  .catch(() => alert('Network error saving zones.'));
}

// Close modal clicking outside
document.getElementById('overlay').addEventListener('click', e => {
  if (e.target === document.getElementById('overlay')) closeEditor();
});

// ── Boot ──────────────────────────────────────────────────────────────────────
loadOrder().then(() => {
  loadFull();
  setInterval(loadFull,   2 * 60 * 1000);
  setInterval(loadPrices, 2 * 1000);
});

// ── Tabs ──────────────────────────────────────────────────────────────────────
function switchTab(tab) {
  document.getElementById('tab-dash').classList.toggle('active', tab === 'dash');
  document.getElementById('tab-chat').classList.toggle('active', tab === 'chat');
  document.getElementById('tab-svc').classList.toggle('active', tab === 'svc');
  document.getElementById('dash-wrap').style.display  = tab === 'dash' ? '' : 'none';
  document.getElementById('chat-wrap').classList.toggle('active', tab === 'chat');
  document.getElementById('svc-wrap').style.display  = tab === 'svc' ? 'block' : 'none';
  if (tab === 'svc' && !svcLoaded) loadSvc();
  if (tab === 'svc' && !svcHistoryLoaded) loadSvcHistory();
}

// ── the analyst / the service ────────────────────────────────────────────────────────
let svcLoaded = false;
let svcHistoryLoaded = false;

function fP2(v) { return v == null ? '—' : '$' + v.toFixed(2); }
function fPct2(v) {
  if (v == null) return '—';
  const cls = v > 0 ? 'up' : v < 0 ? 'dn' : '';
  const sign = v > 0 ? '+' : '';
  return `<span class="${cls}">${sign}${v.toFixed(2)}%</span>`;
}

function renderSvc(data) {
  const body = document.getElementById('svc-body');
  const lc = data.commentary_latest || {};
  let html = '';

  html += `<div class="svc-section"><h3>Commentary</h3>`;
  if (lc.title) {
    html += `<div class="svc-post-title">${lc.title}</div>`;
    html += `<div class="svc-post-date">${lc.date || ''}</div>`;
    html += `<div class="svc-post-body">${(lc.body || '').replace(/</g,'&lt;')}</div>`;
  } else {
    html += `<div class="svc-loading">No commentary available.</div>`;
  }
  if (data.commentary_list && data.commentary_list.length) {
    html += `<div class="svc-recent">`;
    for (const c of data.commentary_list.slice(0, 5)) {
      html += `<div><span>${c.date}</span>${c.title}</div>`;
    }
    html += `</div>`;
  }
  html += `</div>`;

  html += `<div class="svc-section"><h3>Portfolio Additions / Deletions</h3>`;
  html += `<table class="svc-table"><thead><tr><th></th><th>Sym</th><th>Company</th><th>$Add</th><th>$Last</th><th>%Chg</th></tr></thead><tbody>`;
  for (const r of (data.additions || [])) {
    html += `<tr><td class="up">+</td><td>${r.symbol}</td><td>${r.company}</td><td>${fP2(r.price_add)}</td><td>${fP2(r.price_last)}</td><td>${fPct2(r.chg_pct)}</td></tr>`;
  }
  for (const r of (data.deletions || [])) {
    html += `<tr><td class="dn">−</td><td>${r.symbol}</td><td>${r.company}</td><td>${fP2(r.price_add)}</td><td>${fP2(r.price_last)}</td><td>${fPct2(r.chg_pct)}</td></tr>`;
  }
  if (!(data.additions||[]).length && !(data.deletions||[]).length) {
    html += `<tr><td colspan="6" style="color:#555">No recent signals.</td></tr>`;
  }
  html += `</tbody></table></div>`;

  html += `<div class="svc-section"><h3>Open Portfolio</h3>`;
  html += `<table class="svc-table"><thead><tr><th>Sym</th><th>Company</th><th>%Val</th><th>+Date</th><th>$Add</th><th>$Last</th><th>%Chg</th></tr></thead><tbody>`;
  for (const r of (data.open_portfolio || [])) {
    html += `<tr><td>${r.symbol}</td><td>${r.company}</td><td>${r.val_pct!=null?r.val_pct.toFixed(2)+'%':'—'}</td><td>${r.entry_date||'—'}</td><td>${fP2(r.price_add)}</td><td>${fP2(r.price_last)}</td><td>${fPct2(r.chg_pct)}</td></tr>`;
  }
  html += `</tbody></table></div>`;

  body.innerHTML = html;
}

function loadSvc(force) {
  const body = document.getElementById('svc-body');
  body.innerHTML = '<div class="svc-loading">Loading… (scraping Ratings, ~15s)</div>';
  fetch('/api/svc')
    .then(r => r.json())
    .then(data => {
      svcLoaded = true;
      if (data.error) {
        body.innerHTML = `<div class="svc-loading">Error: ${data.error}</div>`;
        return;
      }
      renderSvc(data);
    })
    .catch(e => { body.innerHTML = `<div class="svc-loading">Error: ${e}</div>`; });
}

function renderSvcHistory(data) {
  const el = document.getElementById('svc-history-section');
  const s = data.stats || {};
  let html = `<div class="svc-section"><h3>Trade History (All-Time)</h3>`;

  html += `<div style="display:flex;gap:24px;margin-bottom:14px;font-size:12px">`;
  html += `<div><span style="color:#666">Closed trades</span><br>${s.total_closed ?? '—'}</div>`;
  html += `<div><span style="color:#666">Win rate</span><br>${s.win_rate_pct!=null?s.win_rate_pct.toFixed(1)+'%':'—'}</div>`;
  html += `<div><span style="color:#666">Avg return</span><br>${fPct2(s.avg_return_pct)}</div>`;
  html += `<div><span style="color:#666">Best</span><br>${fPct2(s.best_return_pct)}</div>`;
  html += `<div><span style="color:#666">Worst</span><br>${fPct2(s.worst_return_pct)}</div>`;
  html += `</div>`;

  html += `<div style="max-height:400px;overflow-y:auto">`;
  html += `<table class="svc-table"><thead><tr><th>Sym</th><th>Company</th><th>Entry</th><th>$Entry</th><th>Exit</th><th>$Exit</th><th>%Return</th></tr></thead><tbody>`;
  for (const t of (data.closed_trades || [])) {
    html += `<tr><td>${t.symbol}</td><td>${t.company}</td><td>${t.entry_date||'—'}</td><td>${fP2(t.entry_price)}</td><td>${t.exit_date||'—'}</td><td>${fP2(t.exit_price)}</td><td>${fPct2(t.return_pct)}</td></tr>`;
  }
  html += `</tbody></table></div></div>`;

  el.innerHTML = html;
}

function loadSvcHistory() {
  const el = document.getElementById('svc-history-section');
  fetch('/api/svc_history')
    .then(r => r.json())
    .then(data => {
      svcHistoryLoaded = true;
      if (data.error) {
        el.innerHTML = `<div class="svc-loading">Error: ${data.error}</div>`;
        return;
      }
      renderSvcHistory(data);
    })
    .catch(e => { el.innerHTML = `<div class="svc-loading">Error: ${e}</div>`; });
}

// ── Chat ──────────────────────────────────────────────────────────────────────
const chatHistory = [];

function chatKey(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendChat(); }
}

function linkify(text) {
  const esc = text.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  return esc.replace(/(https?:\/\/[^\s]+)/g,
    url => `<a href="${url}" target="_blank" rel="noopener" style="color:#4af;word-break:break-all">${url}</a>`);
}

function addMsg(text, cls) {
  const el = document.createElement('div');
  el.className = 'msg ' + cls;
  if (cls === 'bot') {
    el.innerHTML = linkify(text);
  } else {
    el.textContent = text;
  }
  document.getElementById('chat-msgs').appendChild(el);
  document.getElementById('chat-msgs').scrollTop = 99999;
  return el;
}

function sendChat() {
  const inp = document.getElementById('chat-in');
  const msg = inp.value.trim();
  if (!msg) return;
  inp.value = '';
  addMsg(msg, 'user');
  const loading = addMsg('...', 'bot loading');
  fetch('/api/chat', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({message: msg, history: chatHistory.slice(-10)})
  })
  .then(r => r.json())
  .then(d => {
    const resp = d.response || 'No response.';
    loading.className = 'msg bot';
    loading.innerHTML = linkify(resp);
    document.getElementById('chat-msgs').scrollTop = 99999;
    chatHistory.push({role: 'user', content: msg});
    chatHistory.push({role: 'assistant', content: resp});
  })
  .catch(e => { loading.className = 'msg bot'; loading.textContent = 'Error: ' + e; });
}
</script>
</body>
</html>"""


_CHAT_SKIP = {"GIVE","ME","FULL","ON","A","THE","FOR","GET","WHAT","IS","ABOUT",
              "REPORT","STOCK","PLEASE","CAN","YOU","TELL","SHOW","AND","OR","IN",
              "MY","WITH","BEST","ALL","STOCKS","AN","HOW","DOES","GIVE","PRICE",
              "RATINGS","FROM","TO","COMMUNITY","EMAIL","FLIGHTS","HOTELS","TRAVEL"}

def _chat_ticker(text):
    for w in re.sub(r"[^A-Za-z\s]", "", text).upper().split():
        if 2 <= len(w) <= 5 and w not in _CHAT_SKIP:
            return w
    return None

def _llm(messages, system="You are the user's personal AI assistant. Be concise and helpful."):
    if not _requests:
        return "requests not available"
    try:
        msgs = [{"role": "system", "content": system}] + messages
        r = _requests.post("http://localhost:11434/api/chat",
            json={"model": "qwen3:14b", "messages": msgs,
                  "stream": False, "options": {"num_ctx": 4096}, "think": False},
            timeout=120)
        if r.ok:
            return r.json().get("message", {}).get("content", "")
    except Exception as e:
        return f"LLM error: {e}"
    return ""

@app.route("/api/chat", methods=["POST"])
def api_chat():
    data    = request.get_json() or {}
    msg     = (data.get("message") or "").strip()
    history = data.get("history", [])   # [{role, content}, ...]
    if not msg:
        return jsonify({"response": "No message."})
    lower  = msg.lower()
    base   = Path(__file__).parent
    python = str(base / "venv" / "bin" / "python")

    if any(k in lower for k in ["report","fibonacci","buy zone","analyst","price target"]):
        t = _chat_ticker(msg)
        if t:
            try:
                r = subprocess.run([python, str(base / "stock_report.py"), t],
                                   capture_output=True, text=True, timeout=30)
                return jsonify({"response": r.stdout.strip() if r.returncode == 0 else f"Error: {r.stderr.strip()}"})
            except Exception as e:
                return jsonify({"response": f"Error: {e}"})
        return jsonify({"response": "Which ticker? e.g. 'report NVDA'"})

    if "ratings" in lower:
        t = _chat_ticker(msg)
        if t:
            row = ratings_db.get_symbol(t)
            if row and row.get("ratings_rank"):
                return jsonify({"response": f"{t} — Rank: {row['ratings_rank']}  VGM: {row.get('vgm_score','-')}  Value: {row.get('value_score','-')}  Growth: {row.get('growth_score','-')}  Mom: {row.get('momentum_score','-')}"})
        with _cache_lock:
            rows = [f"{s:6} Rank:{d['ratings_rank']}  VGM:{d.get('vgm') or '-'}"
                    for s, d in sorted(_cache.items()) if d.get("ratings_rank")]
        return jsonify({"response": "\n".join(rows) if rows else "No Ratings data yet."})

    if any(k in lower for k in ["flight","hotel","travel","fly","trip","vuelo","hotel"]):
        # Use LLM to extract travel params then call travel.search
        extract_prompt = (
            f"Extract travel search params from this message: '{msg}'. "
            "Return ONLY a JSON object. Examples: "
            "{\"type\":\"travel\",\"origin\":\"WAW\",\"destination\":\"LHR\",\"date_out\":\"2026-08-15\",\"date_return\":\"2026-08-20\",\"adults\":1} "
            "or {\"type\":\"hotels\",\"city\":\"Gdansk\",\"check_in\":\"2026-08-15\",\"check_out\":\"2026-08-18\",\"adults\":1} "
            "or {\"type\":\"cars\",\"airport\":\"LHR\",\"pickup\":\"2026-08-15\",\"dropoff\":\"2026-08-20\"}. "
            f"Use IATA airport codes. Today is {__import__('datetime').date.today()}. Return ONLY the JSON, nothing else."
        )
        extracted = _llm([{"role": "user", "content": extract_prompt}], system="")
        try:
            import json as _json
            m = re.search(r"\{.*\}", extracted, re.DOTALL)
            if m:
                p = _json.loads(m.group())
                t2 = p.get("type", "travel")
                if t2 == "travel":
                    args = [python, "-m", "travel.search", "travel",
                            p["origin"], p["destination"], p["date_out"]]
                    date_ret = str(p.get("date_return") or "")
                    if re.match(r'^\d{4}-\d{2}-\d{2}$', date_ret):
                        args.append(date_ret)
                        args.append(str(p.get("adults", 1)))
                elif t2 == "hotels":
                    args = [python, "-m", "travel.search", "hotels",
                            p["city"], p["check_in"], p["check_out"], str(p.get("adults", 1))]
                else:
                    args = [python, "-m", "travel.search", "cars",
                            p["airport"], p["pickup"], p["dropoff"]]
                r = subprocess.run(args, capture_output=True, text=True, timeout=60, cwd=str(base))
                return jsonify({"response": r.stdout.strip() if r.returncode == 0 else f"Error: {r.stderr.strip()}"})
        except Exception as e:
            return jsonify({"response": f"Could not parse travel request: {e}. Try: 'Flights from Warsaw to London Aug 15-20'"})

    if any(k in lower for k in ["community", "analyst", "portfolio", "post"]):
        # Detect subcommand: author, recent, or semantic search
        if any(k in lower for k in ["recent", "latest", "last", "new"]):
            hours = 48
            for w in lower.split():
                if w.isdigit():
                    hours = int(w)
                    break
            r = subprocess.run([python, "-m", "community.query", "recent", str(hours)],
                               capture_output=True, text=True, timeout=30, cwd=str(base))
        elif any(k in lower for k in ["analyst", "portfolio"]):
            r = subprocess.run([python, "-m", "community.query", "author", "the analyst"],
                               capture_output=True, text=True, timeout=30, cwd=str(base))
        else:
            query = re.sub(r"(?i)\bcommunity\b", "", msg).strip() or msg
            r = subprocess.run([python, "-m", "community.query", "search", query],
                               capture_output=True, text=True, timeout=30, cwd=str(base))
        return jsonify({"response": r.stdout.strip() if r.returncode == 0 else f"Community error: {r.stderr.strip()}"})

    if any(k in lower for k in ["email", "correo", "pst", "archivo", "mail"]):
        query = re.sub(r"(?i)\b(email|correo|pst|archivo|mail|search|busca|find)\b", "", msg).strip() or msg
        r = subprocess.run([python, "-m", "email_rag.query", query],
                           capture_output=True, text=True, timeout=60, cwd=str(base))
        return jsonify({"response": r.stdout.strip() if r.returncode == 0 else f"Email search error: {r.stderr.strip()}"})

    # LLM fallback — with conversation history
    messages = history[-10:] + [{"role": "user", "content": msg}]
    return jsonify({"response": _llm(messages)})


@app.route("/api/stock_report/<ticker>")
def api_stock_report(ticker):
    base   = Path(__file__).parent
    python = str(base / "venv" / "bin" / "python")
    script = str(base / "stock_report.py")
    try:
        r = subprocess.run([python, script, ticker.upper()],
                           capture_output=True, text=True, timeout=30)
        return r.stdout if r.returncode == 0 else f"Error: {r.stderr}", 200
    except Exception as e:
        return f"Error: {e}", 500


@app.route("/api/ratings_text")
def api_ratings_text():
    ticker = request.args.get("ticker", "").upper()
    try:
        ratings_db.init()
        if ticker:
            row = ratings_db.get_symbol(ticker)
            if not row:
                return f"No Ratings data for {ticker}."
            return (f"{ticker} — Ratings Rank: {row.get('ratings_rank') or 'N/A'}  "
                    f"VGM: {row.get('vgm_score') or 'N/A'}  "
                    f"Value: {row.get('value_score') or 'N/A'}  "
                    f"Growth: {row.get('growth_score') or 'N/A'}  "
                    f"Momentum: {row.get('momentum_score') or 'N/A'}")
        # All tickers
        with _cache_lock:
            rows = []
            for sym, d in sorted(_cache.items()):
                if d.get("ratings_rank"):
                    rows.append(f"{sym:6} Rank:{d['ratings_rank']}  VGM:{d.get('vgm') or '-'}")
        return "\n".join(rows) if rows else "No Ratings data yet — run: venv/bin/python -m ratings.fetch"
    except Exception as e:
        return f"Error: {e}", 500


@app.route("/api/svc")
def api_svc():
    base   = Path(__file__).parent
    python = str(base / "venv" / "bin" / "python")
    try:
        r = subprocess.run(
            [python, "-m", "ratings.portfolio", "--json"],
            capture_output=True, text=True, timeout=45, cwd=str(base),
        )
        if r.returncode != 0:
            return jsonify({"error": r.stderr.strip()[-500:] or "svc scrape failed"}), 500
        import json as _json
        return jsonify(_json.loads(r.stdout))
    except subprocess.TimeoutExpired:
        return jsonify({"error": "Ratings the service page took too long to load."}), 504
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/svc_history")
def api_svc_history():
    try:
        portfolio_db.init()
        return jsonify({
            "stats": portfolio_db.stats(),
            "closed_trades": portfolio_db.get_closed_trades(limit=1000),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/travel")
def api_travel():
    base   = Path(__file__).parent
    python = str(base / "venv" / "bin" / "python")
    t      = request.args.get("type", "travel")
    try:
        if t == "travel":
            args = [python, "-m", "travel.search", "travel",
                    request.args["origin"], request.args["destination"],
                    request.args["date_out"]]
            if request.args.get("date_return"):
                args.append(request.args["date_return"])
            args.append(request.args.get("adults", "1"))
        elif t == "hotels":
            args = [python, "-m", "travel.search", "hotels",
                    request.args["city"], request.args["check_in"],
                    request.args["check_out"], request.args.get("adults", "1")]
        else:
            args = [python, "-m", "travel.search", "cars",
                    request.args["airport"], request.args["pickup"],
                    request.args["dropoff"]]
        r = subprocess.run(args, capture_output=True, text=True, timeout=60,
                           cwd=str(base))
        return r.stdout if r.returncode == 0 else f"Error: {r.stderr}", 200
    except Exception as e:
        return f"Error: {e}", 500


@app.route("/svc-patterns-report")
def svc_patterns_report():
    # Static deliverable, not wired into the live the service tab on purpose — the user
    # asked for a one-off pattern-analysis report, not a live dashboard view.
    from flask import send_file
    path = Path(__file__).parent / "analysis" / "docs" / "svc-final-report-EN.html"
    return send_file(path)


@app.route("/")
def index():
    from flask import make_response
    resp = make_response(render_template_string(TEMPLATE))
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001, debug=False)
