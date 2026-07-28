"""
Travel search orchestrator.
Usage:
  python travel/search.py travel  WAW LHR 2026-08-15 2026-08-20
  python travel/search.py flights WAW LON 2026-08-15
  python travel/search.py flights WAW LON 2026-08-15 2026-08-22
  python travel/search.py hotels  London 2026-08-15 2026-08-18
  python travel/search.py cars    WAW 2026-08-15 2026-08-20
"""

import re
import sys
from datetime import datetime

from travel.duffel  import search_flights as duffel_flights
from travel.serpapi import search_hotels as serpapi_hotels

IATA_TO_CITY = {
    "LHR": "London", "LON": "London", "LGW": "London",
    "WAW": "Warsaw", "CDG": "Paris",  "ORY": "Paris",
    "MAD": "Madrid", "BCN": "Barcelona", "AMS": "Amsterdam",
    "FCO": "Rome",   "MXP": "Milan",  "FRA": "Frankfurt",
    "GDN": "Gdansk", "KRK": "Krakow", "WRO": "Wroclaw",
    "JFK": "New York", "DXB": "Dubai",
}


def _duration(iso: str) -> str:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?", iso or "")
    if not m:
        return iso
    h, mn = m.group(1) or "0", m.group(2) or "0"
    return f"{h}h {mn}m"


def _flight_row(f: dict) -> str:
    depart_date, depart_time = f["depart"].split()
    arrive_time = f["arrive"].split()[1]
    row = (
        f"\n  {f['airline']}\n"
        f"    {f['price']}  |  {depart_date} | {depart_time} → {arrive_time}"
        f"  |  {_duration(f['duration'])}  |  {f['stops']}\n"
        f"    → {f['link']}"
    )
    return row


def search_travel(origin: str, destination: str, date_out: str,
                  date_return: str = None, adults: int = 1) -> str:
    """Combined travel search: flights + hotels + car rental link."""
    city_name = IATA_TO_CITY.get(destination.upper(), destination)

    nights = 0
    import re as _re
    if date_return and _re.match(r'^\d{4}-\d{2}-\d{2}$', str(date_return)):
        nights = (
            datetime.strptime(date_return, "%Y-%m-%d")
            - datetime.strptime(date_out, "%Y-%m-%d")
        ).days
    else:
        date_return = None

    lines = []

    # ── FLIGHTS ───────────────────────────────────────────
    lines.append(
        f"\n**✈️  FLIGHTS  {origin.upper()} → {destination.upper()}  |  {date_out}"
        + (f" → {date_return}**" if date_return else "  (one-way)**")
    )
    lines.append("─" * 62)

    # ── Low-cost direct links (no API) ────────────────────
    _o, _d, _dt = origin.upper(), destination.upper(), date_out
    _ryr = (f"https://www.ryanair.com/en/gb/trip/flights/select"
            f"?adults={adults}&originIata={_o}&destinationIata={_d}&dateOut={_dt}")
    _wzz = f"https://wizzair.com/en-gb/flights/search#{_o}/{_d}/{_dt}/null/{adults}/0/0/null"
    lines.append(f"\n  🔴 Ryanair  → {_ryr}")
    lines.append(f"  🟣 Wizz Air → {_wzz}")
    lines.append(f"  (prices not available via API — click to check directly)\n")

    try:
        results = duffel_flights(origin, destination, date_out, date_return, adults)
        if results:
            for f in results:
                lines.append(_flight_row(f))
        else:
            lines.append("  No flights found.")
    except Exception as e:
        lines.append(f"  Error: {e}")
    gf = (
        f"https://www.google.com/travel/flights/search"
        f"?q=flights+from+{origin.upper()}+to+{destination.upper()}+on+{date_out}"
    )
    lines.append(f"\n  🔗 All flights: {gf}")

    # ── HOTELS ────────────────────────────────────────────
    lines.append(
        f"\n\n**🏨  HOTELS  {city_name}  |  {date_out} → {date_return or '?'}"
        + (f"  ({nights} nights)**" if nights else "**")
    )
    lines.append("─" * 62)
    try:
        results = serpapi_hotels(city_name, date_out, date_return or date_out, adults)
        if results:
            for h in results:
                rating = f"⭐ {h['rating']}" if h.get("rating") else ""
                lines.append(f"\n  {h['name']}")
                lines.append(f"    {h['stars']}  {rating}  |  {h['price']}")
                if h.get("link"):
                    lines.append(f"    → {h['link']}")
        else:
            lines.append("  No hotels found.")
    except Exception as e:
        lines.append(f"  Error: {e}")

    # ── CAR RENTALS ───────────────────────────────────────
    car_url = (
        f"https://www.google.com/travel/cars"
        f"?pickup={destination.upper()}&pickupdate={date_out}&dropoffdate={date_return or date_out}"
    )
    lines.append(f"\n\n**🚗  CAR RENTALS  {city_name}**")
    lines.append("─" * 62)
    lines.append(f"\n  → {car_url}")

    lines.append(f"\n{'═'*62}\n")
    return "\n".join(lines)


def flights(origin: str, destination: str, date_out: str,
            date_return: str = None, adults: int = 1) -> str:
    lines = [
        f"\n{'═'*62}",
        f"  FLIGHTS  {origin.upper()} → {destination.upper()}",
        f"  Departure: {date_out}"
        + (f"  |  Return: {date_return}" if date_return else "  (one-way)"),
        f"  Passengers: {adults}",
        f"{'═'*62}",
    ]
    try:
        results = duffel_flights(origin, destination, date_out, date_return, adults)
        for f in results or []:
            lines.append(_flight_row(f))
        if not results:
            lines.append("  No flights found.")
    except Exception as e:
        lines.append(f"  Error: {e}")
    gf = (
        f"https://www.google.com/travel/flights/search"
        f"?q=flights+from+{origin.upper()}+to+{destination.upper()}+on+{date_out}"
    )
    lines.append(f"\n  All flights: {gf}")
    lines.append(f"\n{'═'*62}\n")
    return "\n".join(lines)


def hotels(city: str, check_in: str, check_out: str, adults: int = 1) -> str:
    nights = (
        datetime.strptime(check_out, "%Y-%m-%d")
        - datetime.strptime(check_in, "%Y-%m-%d")
    ).days

    lines = [
        f"\n{'═'*62}",
        f"  HOTELS  {city.title()}",
        f"  {check_in} → {check_out}  ({nights} night{'s' if nights != 1 else ''})",
        f"  Guests: {adults}",
        f"{'═'*62}",
    ]

    try:
        results = serpapi_hotels(city, check_in, check_out, adults)
        if not results:
            lines.append("  No availability found.")
        for h in results:
            stars  = "★" * int(h["stars"]) if str(h["stars"]).isdigit() else ""
            rating = f"⭐{h['rating']}" if h.get("rating") else ""
            lines.append(f"\n  {h['name']}")
            lines.append(f"    {stars}  {rating}  |  {h['price']}")
            if h.get("link"):
                lines.append(f"    → {h['link']}")
    except Exception as e:
        lines.append(f"  [Google Hotels] Error: {e}")

    lines.append(f"\n{'═'*62}\n")
    return "\n".join(lines)


def cars(pickup_code: str, pickup_date: str, dropoff_date: str) -> str:
    days = (
        datetime.strptime(dropoff_date, "%Y-%m-%d")
        - datetime.strptime(pickup_date, "%Y-%m-%d")
    ).days

    lines = [
        f"\n{'═'*62}",
        f"  CAR RENTALS  {pickup_code.upper()}",
        f"  {pickup_date} → {dropoff_date}  ({days} day{'s' if days != 1 else ''})",
        f"{'═'*62}",
    ]

    url = (
        f"https://www.google.com/travel/cars"
        f"?pickup={pickup_code}&pickupdate={pickup_date}&dropoffdate={dropoff_date}"
    )
    lines.append(f"\n  Search car rentals directly on Google:\n  → {url}")
    lines.append(f"\n{'═'*62}\n")
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    cmd = sys.argv[1].lower()

    if cmd == "travel":
        if len(sys.argv) < 5:
            print("Usage: python travel/search.py travel <origin> <dest> <date_out> [date_return] [adults]")
            sys.exit(1)
        orig = sys.argv[2]; dest = sys.argv[3]; dout = sys.argv[4]
        dret = sys.argv[5] if len(sys.argv) > 5 else None
        pax  = int(sys.argv[6]) if len(sys.argv) > 6 else 1
        print(search_travel(orig, dest, dout, dret, pax))

    elif cmd == "flights":
        if len(sys.argv) < 5:
            print("Usage: python travel/search.py flights <origin> <dest> <date_out> [date_return] [adults]")
            sys.exit(1)
        orig = sys.argv[2]; dest = sys.argv[3]; dout = sys.argv[4]
        dret = sys.argv[5] if len(sys.argv) > 5 else None
        pax  = int(sys.argv[6]) if len(sys.argv) > 6 else 1
        print(flights(orig, dest, dout, dret, pax))

    elif cmd == "hotels":
        if len(sys.argv) < 5:
            print("Usage: python travel/search.py hotels <city> <check_in> <check_out> [adults]")
            sys.exit(1)
        print(hotels(sys.argv[2], sys.argv[3], sys.argv[4],
                     int(sys.argv[5]) if len(sys.argv) > 5 else 1))

    elif cmd == "cars":
        if len(sys.argv) < 5:
            print("Usage: python travel/search.py cars <airport_code> <pickup_date> <dropoff_date>")
            sys.exit(1)
        print(cars(sys.argv[2], sys.argv[3], sys.argv[4]))

    else:
        print(f"Unknown command: {cmd}. Use 'travel', 'flights', 'hotels' or 'cars'.")
        sys.exit(1)
