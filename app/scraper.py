"""Fetches a live price for one route/date using faster-flights, which
queries Google Flights' own internal (signed, protobuf-encoded) request
format rather than driving a full browser. That means: no headless
Chromium fighting Cloudflare, far fewer bytes moved, and a Playwright
fallback built into the library if the lightweight path ever gets blocked.

This still isn't a documented public API and can break or get rate-limited
- see README for how the scheduler treats a scrape failure as distinct
from "no price available"."""

from dataclasses import dataclass
from datetime import date

from fast_flights import FlightQuery, Passengers, ShoppingOptions, create_query, get_flights


@dataclass
class PriceResult:
    status: str  # "ok" | "empty" | "blocked" | "error"
    price: float | None = None
    airline: str | None = None
    error: str | None = None


def fetch_price(
    from_airport: str,
    to_airport: str,
    depart_date: date,
    return_date: date | None = None,
) -> PriceResult:
    flights = [FlightQuery(date=depart_date.isoformat(), from_airport=from_airport, to_airport=to_airport)]
    if return_date:
        flights.append(
            FlightQuery(date=return_date.isoformat(), from_airport=to_airport, to_airport=from_airport)
        )

    query = create_query(
        flights=flights,
        trip="round-trip" if return_date else "one-way",
        seat="economy",
        passengers=Passengers(adults=1),
        currency="USD",
    )

    try:
        results = get_flights(query, shopping=ShoppingOptions(ranking_mode="cheapest"))
    except Exception as exc:  # noqa: BLE001 - genuinely want to catch anything here
        message = str(exc).lower()
        if "block" in message or "captcha" in message or "403" in message:
            return PriceResult(status="blocked", error=str(exc))
        return PriceResult(status="error", error=str(exc))

    if not results:
        return PriceResult(status="empty")

    cheapest = min(results, key=lambda f: f.price)
    return PriceResult(status="ok", price=float(cheapest.price), airline=", ".join(cheapest.airlines))
