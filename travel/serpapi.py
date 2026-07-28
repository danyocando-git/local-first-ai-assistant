"""
SerpAPI client — hotels via Google Hotels, cars via Google Cars.
Free tier: 250 searches/month. serpapi.com
"""

import os
import requests
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

_API_KEY = os.getenv("SERPAPI_KEY", "")
_BASE    = "https://serpapi.com/search"


def search_hotels(city: str, check_in: str, check_out: str,
                  adults: int = 1, currency: str = "EUR",
                  max_results: int = 10) -> list[dict]:
    params = {
        "engine":         "google_hotels",
        "q":              f"hotels in {city}",
        "check_in_date":  check_in,
        "check_out_date": check_out,
        "adults":         adults,
        "currency":       currency,
        "api_key":        _API_KEY,
        "hl":             "en",
    }
    resp = requests.get(_BASE, params=params, timeout=20)
    resp.raise_for_status()

    results = []
    for h in resp.json().get("properties", [])[:max_results]:
        try:
            rate   = h.get("rate_per_night", {})
            price  = rate.get("lowest", "N/A")
            stars  = h.get("extracted_hotel_class", "")
            rating = h.get("overall_rating", "")
            results.append({
                "name":   h.get("name", "N/A"),
                "stars":  stars,
                "rating": rating,
                "price":  f"{price}/night",
                "link":   h.get("link", ""),
                "source": "Google Hotels",
            })
        except Exception:
            continue

    def _price_val(h):
        try:
            return float(h["price"].replace("/night", "").strip().lstrip("€$£").replace(",", ""))
        except Exception:
            return 9999

    results.sort(key=_price_val)
    return results


def search_cars(pickup_city: str, pickup_date: str, dropoff_date: str,
                currency: str = "EUR") -> list[dict]:
    params = {
        "engine":        "google_cars",
        "pickup_city":   pickup_city,
        "pickup_date":   pickup_date,
        "dropoff_date":  dropoff_date,
        "currency":      currency,
        "api_key":       _API_KEY,
        "hl":            "en",
    }
    resp = requests.get(_BASE, params=params, timeout=20)
    resp.raise_for_status()

    results = []
    for r in resp.json().get("rental_cars", []):
        try:
            results.append({
                "provider": r.get("company", {}).get("name", "N/A"),
                "category": r.get("vehicle", {}).get("type", "N/A"),
                "seats":    r.get("vehicle", {}).get("seats", ""),
                "price":    r.get("price", {}).get("rate", "N/A"),
                "source":   "Google Cars",
            })
        except Exception:
            continue
    return results
