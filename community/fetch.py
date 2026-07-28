"""
Community — Fetch new posts from all configured communities.
Runs every 2 hours via launchd. Stores to SQLite + ChromaDB.

Usage:
  cd ~/home-ai && venv/bin/python community/fetch.py
"""

import sys
import json
import time
import random
import hashlib
from pathlib import Path

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

from community import db

CONFIG_FILE = Path(__file__).parent / "config.json"
STATE_FILE  = Path(__file__).parent / "storage_state.json"


def _load_config() -> dict:
    if not CONFIG_FILE.exists():
        print("✗ community/config.json not found.")
        sys.exit(1)
    return json.loads(CONFIG_FILE.read_text())


def _post_id(url: str, author: str, content: str) -> str:
    return hashlib.md5(f"{url}{author}{content[:100]}".encode()).hexdigest()


def _extract_posts(page, community_name: str) -> list[dict]:
    posts = []
    time.sleep(3)

    # Scroll to load more posts
    for _ in range(3):
        page.evaluate("window.scrollBy(0, 800)")
        time.sleep(1.5)

    # Try structured selectors (Community post cards)
    cards = page.query_selector_all(
        "[data-testid='post-card'], .post-card, [class*='PostCard'], "
        "[class*='post_card'], article[class*='post']"
    )

    if not cards:
        # Fallback: any div that looks like a post feed item
        cards = page.query_selector_all("div[class*='feed'] > div, div[class*='Feed'] > div")

    for card in cards[:50]:
        try:
            # Author
            author_el = card.query_selector(
                "[class*='author'], [class*='Author'], [data-testid='author-name'], "
                "a[href*='/@'], span[class*='name']"
            )
            author = author_el.inner_text().strip() if author_el else ""

            # Date
            date_el = card.query_selector(
                "time, [class*='date'], [class*='Date'], [class*='timestamp']"
            )
            date = date_el.get_attribute("datetime") or date_el.inner_text() if date_el else ""

            # Content
            content_el = card.query_selector(
                "[class*='content'], [class*='Content'], [class*='body'], [class*='Body'], p"
            )
            content = content_el.inner_text().strip() if content_el else card.inner_text()[:1000]

            # URL
            link_el = card.query_selector("a[href*='/p/'], a[href*='/post/'], a[class*='title']")
            url = ""
            if link_el:
                href = link_el.get_attribute("href") or ""
                url = href if href.startswith("http") else f"https://www.community.com{href}"

            if not author or not content or len(content) < 20:
                continue

            post_id = _post_id(url or community_name, author, content)
            posts.append({
                "id":        post_id,
                "community": community_name,
                "author":    author,
                "date":      date,
                "content":   content[:3000],
                "url":       url,
            })
        except Exception:
            continue

    return posts


def fetch():
    if not STATE_FILE.exists():
        print("✗ No session found. Run: venv/bin/python community/login.py")
        sys.exit(1)

    config = _load_config()
    db.init()
    db.retry_pending_embeds()

    communities   = config.get("communities", [])
    watch_authors = [a.lower() for a in config.get("watch_authors", [])]

    print(f"\n{'═'*56}")
    print("  Community — Fetching posts")
    print(f"  {len(communities)} communities  |  {len(watch_authors)} watched authors")
    print(f"{'═'*56}\n")

    total_new = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(
            storage_state=str(STATE_FILE),
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
        )
        page = ctx.new_page()

        for community in communities:
            name = community["name"]
            url  = community["url"]
            print(f"▶ {name}")

            try:
                page.goto(url, wait_until="domcontentloaded", timeout=20_000)

                # Check if redirected to login
                if "login" in page.url or "signin" in page.url:
                    print("  ! Session expired — re-run community/login.py")
                    break

                posts = _extract_posts(page, name)
                new_count = 0

                for post in posts:
                    if db.post_exists(post["id"]):
                        continue
                    db.insert_post(post)
                    db.embed_post(post)
                    new_count += 1
                    total_new += 1

                    # Log watched author hits
                    if watch_authors and any(
                        wa in post["author"].lower() for wa in watch_authors
                    ):
                        print(f"  ★ NEW from watched author: {post['author']}")

                print(f"  ✓ {len(posts)} posts found  |  {new_count} new")

            except PWTimeout:
                print(f"  ✗ Timeout loading {url}")
            except Exception as e:
                print(f"  ✗ Error: {e}")

            time.sleep(random.uniform(2.0, 4.0))

        browser.close()

    print(f"\n  Done. {total_new} new posts indexed.\n")


if __name__ == "__main__":
    fetch()
