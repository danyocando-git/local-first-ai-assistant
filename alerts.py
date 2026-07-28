import yfinance as yf
import pandas as pd
import json
import os
from datetime import datetime

STATE_FILE = "alert_state.json"


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            data = json.load(f)
            return {k: v["in_zone"] for k, v in data.get("tickers", {}).items()}
    return {}


def save_state(tickers):
    data = {
        "last_updated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "tickers": tickers,
    }
    with open(STATE_FILE, "w") as f:
        json.dump(data, f, indent=2)


def main():
    zones = pd.read_csv("buy_zones.csv")
    previous = load_state()
    current = {}

    print(f"=== BUY ZONE CHECK — {datetime.now().strftime('%Y-%m-%d %H:%M')} ===\n")

    for _, row in zones.iterrows():
        symbol = row["symbol"]
        low = float(row["low"])
        high = float(row["high"])
        try:
            price = yf.Ticker(symbol).fast_info.last_price
            in_zone = low <= price <= high
            current[symbol] = {
                "symbol": symbol,
                "price": round(price, 2),
                "low": low,
                "high": high,
                "in_zone": in_zone,
            }

            status = "✅ IN BUY ZONE" if in_zone else "❌ Outside zone"
            print(f"{symbol}: ${price:.2f} | Zone: ${low}–${high} | {status}")

            if in_zone and not previous.get(symbol, False):
                print(f"  → NEW ENTRY into buy zone")

        except Exception as e:
            print(f"{symbol}: Error — {e}")
            # Preserve previous state on error so next run doesn't re-alert as NEW ENTRY
            current[symbol] = previous.get(symbol, {
                "symbol": symbol, "price": 0,
                "low": low, "high": high, "in_zone": False,
            })

    save_state(current)
    print(f"\nDone. Dashboard: http://localhost:5001")


if __name__ == "__main__":
    main()
