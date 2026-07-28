import yfinance as yf
import pandas as pd


def check(csv_path="buy_zones.csv"):
    zones = pd.read_csv(csv_path)
    results = []
    for _, row in zones.iterrows():
        symbol = row["symbol"]
        low    = float(row["low"])
        high   = float(row["high"])
        try:
            price   = yf.Ticker(symbol).fast_info.last_price
            in_zone = low <= price <= high
            results.append({
                "symbol":  symbol,
                "price":   round(price, 2),
                "low":     low,
                "high":    high,
                "in_zone": in_zone,
            })
        except Exception as e:
            results.append({"symbol": symbol, "error": str(e)})
    return results


if __name__ == "__main__":
    print("=== BUY ZONE ALERT CHECK ===\n")
    for r in check():
        if "error" in r:
            print(f"{r['symbol']}: Error — {r['error']}")
        else:
            status = "✅ IN BUY ZONE" if r["in_zone"] else "❌ Outside zone"
            print(f"{r['symbol']}: ${r['price']:.2f} | Zone: ${r['low']}–${r['high']} | {status}")
