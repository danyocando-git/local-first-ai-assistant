import yfinance as yf
import pandas as pd
import sys
import os
from datetime import datetime


def get_buy_zone(symbol):
    csv_path = os.path.join(os.path.dirname(__file__), "buy_zones.csv")
    zones = pd.read_csv(csv_path)
    row = zones[zones["symbol"] == symbol]
    if not row.empty:
        return float(row.iloc[0]["low"]), float(row.iloc[0]["high"])
    return None, None


def fibonacci_levels(high, low):
    diff = high - low
    return {
        "0.0%  (High)": round(high, 2),
        "23.6%":        round(high - 0.236 * diff, 2),
        "38.2%":        round(high - 0.382 * diff, 2),
        "50.0%":        round(high - 0.500 * diff, 2),
        "61.8%":        round(high - 0.618 * diff, 2),
        "78.6%":        round(high - 0.786 * diff, 2),
        "100%  (Low)":  round(low, 2),
    }


def generate_report(symbol):
    symbol = symbol.upper().strip()
    ticker = yf.Ticker(symbol)
    info = ticker.info

    price = ticker.fast_info.last_price

    buy_low, buy_high = get_buy_zone(symbol)
    in_zone = (buy_low <= price <= buy_high) if buy_low is not None and buy_high is not None else None

    target_mean  = info.get("targetMeanPrice")
    target_high  = info.get("targetHighPrice")
    target_low   = info.get("targetLowPrice")
    num_analysts = info.get("numberOfAnalystOpinions")
    recommendation = info.get("recommendationKey", "n/a").upper()

    week52_high = info.get("fiftyTwoWeekHigh")
    week52_low  = info.get("fiftyTwoWeekLow")
    fib = fibonacci_levels(week52_high, week52_low) if week52_high and week52_low else None

    news = (ticker.news or [])[:5]

    lines = []
    lines.append(f"\n{'='*56}")
    lines.append(f"  STOCK REPORT — {symbol}")
    lines.append(f"  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append(f"{'='*56}")

    lines.append(f"\nLIVE PRICE")
    lines.append(f"  ${price:.2f}")

    lines.append(f"\nBUY ZONE")
    if buy_low is not None and buy_high is not None:
        zone_label = "IN BUY ZONE" if in_zone else "Outside buy zone"
        lines.append(f"  ${buy_low} – ${buy_high}  |  {zone_label}")
    else:
        lines.append(f"  Not defined — pending confirmation from the user")

    lines.append(f"\nANALYST CONSENSUS")
    if target_mean:
        upside = ((target_mean - price) / price) * 100
        lines.append(f"  Recommendation : {recommendation}")
        lines.append(f"  Price target   : ${target_mean:.2f}  ({upside:+.1f}% from current)")
        lines.append(f"  Range          : ${target_low:.2f} – ${target_high:.2f}")
        lines.append(f"  # of analysts  : {num_analysts}")
    else:
        lines.append(f"  No analyst data available for {symbol}")

    lines.append(f"\nFIBONACCI LEVELS  (52-week range)")
    if fib:
        lines.append(f"  52w High: ${week52_high:.2f}   52w Low: ${week52_low:.2f}")
        lines.append("")
        for label, value in fib.items():
            near = abs(value - price) / price < 0.015
            marker = "  <-- current price" if near else ""
            lines.append(f"  {label:<16} ${value:>10.2f}{marker}")
    else:
        lines.append(f"  No 52-week data available for {symbol}")

    lines.append(f"\nLATEST NEWS")
    if news:
        for item in news:
            title = item.get("content", {}).get("title") or item.get("title", "")
            if title:
                lines.append(f"  - {title}")
    else:
        lines.append(f"  No recent news found for {symbol}")

    lines.append(f"\n{'='*56}\n")

    return "\n".join(lines)


if __name__ == "__main__":
    symbol = sys.argv[1] if len(sys.argv) > 1 else input("Ticker: ")
    try:
        print(generate_report(symbol))
    except Exception as e:
        print(f"Error generating report for {symbol}: {e}")
