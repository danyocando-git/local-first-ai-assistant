"""
Duffel API client — flight search.
Docs: https://duffel.com/docs/api
"""

import os
import requests
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

_API_KEY = os.getenv("DUFFEL_API_KEY", "")
_BASE    = "https://api.duffel.com"
_HEADERS = {
    "Authorization":  f"Bearer {_API_KEY}",
    "Duffel-Version": "v2",
    "Accept":         "application/json",
    "Content-Type":   "application/json",
}


def search_flights(origin: str, destination: str, date_out: str,
                   date_return: str = None, adults: int = 1,
                   cabin: str = "economy", max_results: int = 50) -> list[dict]:
    slices = [{"origin": origin.upper(), "destination": destination.upper(),
               "departure_date": date_out}]
    if date_return:
        slices.append({"origin": destination.upper(), "destination": origin.upper(),
                       "departure_date": date_return})

    passengers = [{"type": "adult"} for _ in range(adults)]

    resp = requests.post(
        f"{_BASE}/air/offer_requests",
        headers=_HEADERS,
        json={"data": {"slices": slices, "passengers": passengers,
                       "cabin_class": cabin}},
        params={"return_offers": "true"},
        timeout=30,
    )
    resp.raise_for_status()

    raw = []
    for offer in resp.json().get("data", {}).get("offers", [])[:max_results]:
        try:
            price_val = float(offer["total_amount"])
            price     = f"{offer['total_amount']} {offer['total_currency']}"
            slc       = offer["slices"][0]
            segs      = slc["segments"]
            first, last = segs[0], segs[-1]
            stops    = len(segs) - 1
            airline  = first.get("marketing_carrier", {}).get("name", "N/A")
            depart   = first["departing_at"].replace("T", " ")[:16]
            arrive   = last["arriving_at"].replace("T", " ")[:16]
            link = (
                f"https://www.google.com/travel/flights/search"
                f"?q=flights+from+{origin.upper()}+to+{destination.upper()}"
                f"+on+{date_out}+{airline.replace(' ', '+')}"
            )
            raw.append({
                "airline":   airline,
                "price":     price,
                "price_val": price_val,
                "from":      first["origin"]["iata_code"],
                "to":        last["destination"]["iata_code"],
                "depart":    depart,
                "arrive":    arrive,
                "duration":  slc.get("duration", ""),
                "stops":     "Direct" if stops == 0 else f"{stops} stop{'s' if stops > 1 else ''}",
                "link":      link,
                "source":    "Duffel",
            })
        except Exception:
            continue

    # Sort by price first, then dedup by airline+departure — keeps cheapest variant
    raw.sort(key=lambda x: x["price_val"])
    seen = set()
    results = []
    for r in raw:
        key = f"{r['airline']}|{r['depart']}"
        if key not in seen:
            seen.add(key)
            del r["price_val"]
            results.append(r)
    return results
