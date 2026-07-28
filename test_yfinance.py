import yfinance as yf

tickers = [
    "MU", "LITE", "COHR", "TSM", "AAOI", "GLW", "AVGO", "SMCI",
    "SIMO", "NVDA", "WYFI", "BE", "AMD", "OUST", "CLS", "NOW",
    "GOOGL", "STRL", "META", "CRDO", "ANET", "LLY", "MRVL", "SIVEF",
    "ONDS", "KEEL", "CRWV", "TRT", "IREN", "FN", "WDC", "STX",
    "DELL", "INOD", "MSFT", "CRM", "NBIS", "CEVA", "TSLA", "INTC",
    "QCOM", "MPWR", "VIAV", "AMSC", "AXTI", "PENG", "FLEX", "FORM",
    "FCEL", "CIEN", "XFABF", "SNDK", "LRCX", "KLAC", "VRT", "P",
    "ASML", "QQQ"
]

for symbol in tickers:
    try:
        ticker = yf.Ticker(symbol)
        price = ticker.fast_info.last_price
        print(f"{symbol}: ${price:.2f}")
    except Exception as e:
        print(f"{symbol}: Error - {e}")