"""
Ratings — One-time login.
Run this ONCE on the Mac Mini with a visible browser:
  cd ~/home-ai && venv/bin/python ratings/login.py

the user logs in manually, then presses Enter in the terminal.
Session is saved to ratings/storage_state.json — subsequent runs use it automatically.
"""

from pathlib import Path
from playwright.sync_api import sync_playwright

STATE_FILE = Path(__file__).parent / "storage_state.json"


def main():
    print("\n" + "═" * 56)
    print("  Ratings — One-time Login")
    print("═" * 56)
    print("\n  A browser window will open.")
    print("  1. Log in to ratings.com with the user's credentials.")
    print("  2. Once logged in, come back here and press Enter.")
    print("  Session will be saved automatically.\n")

    input("  Press Enter to open the browser...")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            slow_mo=50,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
        )
        ctx = browser.new_context(
            viewport={"width": 1280, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/136.0.0.0 Safari/537.36"
            ),
            locale="en-US",
            timezone_id="America/New_York",
        )
        # Hide webdriver flag
        ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        page = ctx.new_page()
        page.goto("https://www.ratings.com", wait_until="domcontentloaded")

        print("\n  Browser opened. Log in and then come back here.")
        input("  Press Enter once you are logged in to ratings.com...")

        # Verify login by checking for user-specific element
        try:
            page.wait_for_selector(".user-nav, .welcome-user, #user-name, .account-menu",
                                   timeout=5_000)
            print("\n  ✓ Login detected.")
        except Exception:
            print("\n  ! Could not auto-detect login — saving session anyway.")

        ctx.storage_state(path=str(STATE_FILE))
        browser.close()

    print(f"  ✓ Session saved to: {STATE_FILE}")
    print("  You won't need to log in again unless the session expires.")
    print("  To refresh: just run this script again.\n")


if __name__ == "__main__":
    main()
