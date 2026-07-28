"""
Community — One-time login.
Run ONCE on the Mac Mini:
  cd ~/home-ai && venv/bin/python community/login.py

the user logs in manually in the browser window, then presses Enter.
Session saved to community/storage_state.json — all future runs use it automatically.
"""

from pathlib import Path
from playwright.sync_api import sync_playwright

STATE_FILE = Path(__file__).parent / "storage_state.json"


def main():
    print("\n" + "═" * 56)
    print("  Community — One-time Login")
    print("═" * 56)
    print("\n  A browser window will open.")
    print("  1. Log in to community.com with the user's credentials.")
    print("  2. Once logged in, come back here and press Enter.")
    print("  Session will be saved automatically.\n")

    input("  Press Enter to open the browser...")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, slow_mo=50)
        ctx = browser.new_context(
            viewport={"width": 1280, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
        )
        page = ctx.new_page()
        page.goto("https://www.community.com/login", wait_until="domcontentloaded")

        print("\n  Browser opened. Log in and then come back here.")
        input("  Press Enter once you are logged in to community.com...")

        ctx.storage_state(path=str(STATE_FILE))
        browser.close()

    print(f"\n  ✓ Session saved to: {STATE_FILE}")
    print("  You won't need to log in again unless the session expires.\n")


if __name__ == "__main__":
    main()
