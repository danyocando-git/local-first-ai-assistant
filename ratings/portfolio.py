"""
the service (the analyst, Ratings) — live scraper for the dashboard's "the analyst" tab.
Reuses the same saved Ratings Playwright session and anti-detection browser
config as ratings/fetch.py (bare headless launches get blocked by Imperva's WAF
on this section).

Usage:
  venv/bin/python -m ratings.portfolio            human-readable
  venv/bin/python -m ratings.portfolio --json      JSON for dashboard.py to consume
"""

import re
import sys
import json as _json
from pathlib import Path
from playwright.sync_api import sync_playwright

STATE_FILE = Path(__file__).parent / "storage_state.json"
INDEX_URL = "https://www.ratings.com/svc/index.php"
COMMENTARY_URL = "https://www.ratings.com/svc/commentary.php"


PERFORMANCE_URL = "https://www.ratings.com/svc/performance.php"
TRADES_XLSX = Path(__file__).parent / "svc_trades_export.xlsx"


def _launch_ctx(p, accept_downloads=False):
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
        accept_downloads=accept_downloads,
    )
    ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
    return browser, ctx


def sync_trades() -> dict:
    """Download the 'Export All Transactions' file from the Performance tab and
    import it into portfolio.db, then archive any new commentary posts in the same
    browser session (see archive_new_commentary — avoids launching a second
    Playwright browser in the same run). Meant to run daily via launchd
    (com.homeai.svc.plist), same cadence as ratings/fetch.py, so Trade History
    in the dashboard doesn't depend on the user remembering to re-export manually."""
    from ratings import portfolio_db

    with sync_playwright() as p:
        browser, ctx = _launch_ctx(p, accept_downloads=True)
        page = ctx.new_page()
        page.goto(PERFORMANCE_URL, wait_until="networkidle", timeout=30000)
        try:
            page.wait_for_selector("a:has-text('Export All Transactions')", timeout=15000)
        except Exception:
            pass  # slow-loading widgets on the page — fall through to the explicit check below

        link = page.query_selector("a:has-text('Export All Transactions')")
        if not link:
            browser.close()
            raise RuntimeError("'Export All Transactions' link not found on performance.php")

        with page.expect_download(timeout=20000) as dl_info:
            link.click()
        download = dl_info.value
        download.save_as(str(TRADES_XLSX))

        result = portfolio_db.import_all_trades_xlsx(str(TRADES_XLSX))
        result["commentary_archived"] = archive_new_commentary(page)

        browser.close()

    return result


def _num(s: str) -> float | None:
    if not s:
        return None
    s = s.replace(",", "").replace("%", "").replace("$", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _parse_portfolio_table(page, selector: str) -> list[dict]:
    rows = page.query_selector_all(f"{selector} tbody tr")
    out = []
    for tr in rows:
        first_td = tr.query_selector("td")
        if first_td and "no-signal" in (first_td.get_attribute("class") or ""):
            continue

        company_el = tr.query_selector("th.company")
        company = company_el.get_attribute("title") if company_el else None

        sym_link = tr.query_selector("td.symbol a[rel]")
        symbol = sym_link.get_attribute("rel") if sym_link else None
        if not symbol:
            continue

        type_el  = tr.query_selector("td.type")
        val_el   = tr.query_selector("td.value-percent")
        date_els = tr.query_selector_all("td.date-add")
        add_el   = tr.query_selector("td.price-add")
        last_el  = tr.query_selector("td.price-last")
        chg_el   = tr.query_selector("td.change-percent")

        entry_date = date_els[0].inner_text().strip() if len(date_els) > 0 else None
        rpt_date   = date_els[1].inner_text().strip() if len(date_els) > 1 else None
        chg_text   = chg_el.inner_text().strip() if chg_el else None
        chg_class  = chg_el.get_attribute("class") if chg_el else ""

        out.append({
            "company":    company,
            "symbol":     symbol.upper(),
            "type":       type_el.inner_text().strip() if type_el else None,
            "val_pct":    _num(val_el.inner_text()) if val_el else None,
            "entry_date": entry_date,   # may be "Details >>" for multi-lot positions
            "rpt_date":   rpt_date,
            "price_add":  _num(add_el.inner_text()) if add_el else None,
            "price_last": _num(last_el.inner_text()) if last_el else None,
            "chg_pct":    _num(chg_text) if chg_text else None,
            "gain":       "gain" in (chg_class or ""),
        })
    return out


def fetch_open_portfolio(page) -> list[dict]:
    return _parse_portfolio_table(page, "table#port_sort")


def fetch_deletions(page) -> list[dict]:
    return _parse_portfolio_table(page, "table#del_sort")


def fetch_additions(page) -> list[dict]:
    return _parse_portfolio_table(page, "table.display:not([id])")


def fetch_commentary_list(page, limit: int = 10) -> list[dict]:
    """List of recent commentary posts from the sidebar archive links."""
    links = page.eval_on_selector_all(
        "a[href*='commentary.php?cid=']",
        "els => els.map(e => ({href: e.href, text: e.innerText.trim()}))"
    )
    out, seen = [], set()
    for l in links:
        m = re.match(r"^(\d{1,2}/\d{1,2}/\d{2})(.+)$", l["text"])
        cid_m = re.search(r"cid=(\d+)", l["href"])
        if not m or not cid_m:
            continue
        cid = cid_m.group(1)
        if cid in seen:
            continue
        seen.add(cid)
        out.append({"cid": cid, "date": m.group(1), "title": m.group(2).strip(), "url": l["href"]})
        if len(out) >= limit:
            break
    return out


def _scrape_commentary_article(page) -> dict:
    """Shared scraping logic for a commentary.php article already loaded
    (either the latest post, or a specific ?cid=X post — same page template)."""
    title_el = page.query_selector("article h4, .clear h4")
    date_el  = page.query_selector("article p.ts_post, .clear p.ts_post")
    body_el  = page.query_selector("article")
    title = title_el.inner_text().strip() if title_el else None
    date  = date_el.inner_text().replace("Posted on", "").strip() if date_el else None
    body  = body_el.inner_text().strip() if body_el else None

    # article's inner_text repeats title/"Posted on"/"Read Full Article" before
    # the actual content — strip that boilerplate since title/date are separate fields
    if body and title and body.startswith(title):
        body = body[len(title):]
        body = re.sub(r"^\s*Posted on [\d/]+\s*", "", body)
        body = re.sub(r"^\s*Read Full Article\s*", "", body)
        body = body.strip()

    return {"title": title, "date": date, "body": body}


def fetch_latest_commentary_body(page) -> dict:
    """commentary.php with no cid renders the latest post directly."""
    page.goto(COMMENTARY_URL, wait_until="networkidle", timeout=30000)
    try:
        page.wait_for_selector("article h4, .clear h4", timeout=15000)
    except Exception:
        pass
    return _scrape_commentary_article(page)


def fetch_commentary_body_by_cid(page, cid: str) -> dict:
    """Fetch one specific historical commentary post by its cid."""
    page.goto(f"{COMMENTARY_URL}?cid={cid}", wait_until="networkidle", timeout=30000)
    try:
        page.wait_for_selector("article h4, .clear h4", timeout=15000)
    except Exception:
        pass
    return _scrape_commentary_article(page)


def archive_new_commentary(page) -> int:
    """Persist any commentary posts not yet in commentary (schema existed,
    upsert_commentary() existed, nothing ever called it — the sidebar list was
    only ever shown live and discarded on every dashboard load). The sidebar
    only exposes the last ~10 posts, so this is a one-time catch-up of recent
    history; after that it typically finds 0-1 new posts per daily run.
    Returns the number of new posts archived."""
    from ratings import portfolio_db

    commentary_list = fetch_commentary_list(page, limit=10)
    n_new = 0
    for c in commentary_list:
        if portfolio_db.commentary_cid_exists(c["cid"]):
            continue
        body_data = fetch_commentary_body_by_cid(page, c["cid"])
        portfolio_db.upsert_commentary(
            cid=c["cid"],
            post_date=c["date"],
            title=body_data.get("title") or c["title"],
            body=body_data.get("body") or "",
        )
        n_new += 1
    return n_new


def fetch_all() -> dict:
    with sync_playwright() as p:
        browser, ctx = _launch_ctx(p)
        page = ctx.new_page()

        page.goto(INDEX_URL, wait_until="networkidle", timeout=30000)
        try:
            page.wait_for_selector("table#port_sort tbody tr", timeout=15000)
        except Exception:
            pass  # empty portfolio is a valid (if unlikely) state
        page.wait_for_timeout(500)
        open_portfolio = fetch_open_portfolio(page)
        deletions      = fetch_deletions(page)
        additions      = fetch_additions(page)

        commentary_list = fetch_commentary_list(page, limit=10)
        latest = fetch_latest_commentary_body(page)

        browser.close()

    return {
        "open_portfolio": open_portfolio,
        "additions": additions,
        "deletions": deletions,
        "commentary_latest": latest,
        "commentary_list": commentary_list,
    }


def format_text(data: dict) -> str:
    lines = []
    lines.append("=" * 60)
    lines.append("  THE ANALYST — the service")
    lines.append("=" * 60)

    lines.append("\n── COMMENTARY " + "─" * 45)
    lc = data["commentary_latest"]
    if lc.get("title"):
        lines.append(f"{lc['title']}  ({lc.get('date','')})")
        lines.append(lc.get("body") or "")
    lines.append("\nRecent posts:")
    for c in data["commentary_list"][:5]:
        lines.append(f"  {c['date']}  {c['title']}")

    lines.append("\n── PORTFOLIO ADDITIONS/DELETIONS " + "─" * 25)
    if data["additions"]:
        for r in data["additions"]:
            lines.append(f"  + {r['symbol']:6} {r['company']:30} @ {r['price_add']}")
    else:
        lines.append("  No current additions.")
    if data["deletions"]:
        for r in data["deletions"]:
            lines.append(f"  - {r['symbol']:6} {r['company']:30} {r['chg_pct']:+.2f}%")
    else:
        lines.append("  No current deletions.")

    lines.append("\n── OPEN PORTFOLIO " + "─" * 40)
    for r in data["open_portfolio"]:
        sign = "+" if r["gain"] else ""
        lines.append(f"  {r['symbol']:6} {r['company']:28} {r['val_pct']:>5.2f}%  "
                      f"${r['price_add']:>8} → ${r['price_last']:>8}  {sign}{r['chg_pct']:.2f}%")

    return "\n".join(lines)


if __name__ == "__main__":
    if "--sync-trades" in sys.argv:
        result = sync_trades()
        print(f"Trade history synced — {result['imported']} rows imported into portfolio.db, "
              f"{result['commentary_archived']} new commentary post(s) archived")
    else:
        data = fetch_all()
        if "--json" in sys.argv:
            print(_json.dumps(data))
        else:
            print(format_text(data))
