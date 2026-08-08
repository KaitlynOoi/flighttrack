"""Fetches live prices for one route/date using faster-flights, which
queries Google Flights' own internal (signed, protobuf-encoded) request
format rather than driving a full browser. That means: no headless
Chromium fighting Cloudflare, far fewer bytes moved, and a Playwright
fallback built into the library if the lightweight path ever gets blocked.

This still isn't a documented public API and can break or get rate-limited
- see README for how the scheduler treats a scrape failure as distinct
from "no price available"."""

from dataclasses import dataclass, field
from datetime import date

from fast_flights import (
    FlightQuery,
    Passengers,
    ShoppingOptions,
    build_booking_url,
    build_selected_search_url,
    create_query,
    get_flights,
)
from fast_flights.querying import SelectedSegment


@dataclass
class Offer:
    price: float
    airline: str
    booking_url: str | None  # deep link pre-selecting this exact offer, if buildable


@dataclass
class SearchResult:
    status: str  # "ok" | "empty" | "blocked" | "error"
    offers: list[Offer] = field(default_factory=list)  # cheapest first
    search_url: str | None = None  # stable Google Flights search page for this route/date
    error: str | None = None

    @property
    def cheapest(self) -> Offer | None:
        return self.offers[0] if self.offers else None


def _leg_groups(flights: list, outbound_to: str) -> list[list]:
    """Split a flat list of flight segments into [outbound_segments, return_segments]
    by watching for the first segment that lands at the final destination."""
    legs: list[list] = []
    current: list = []
    reached_destination = False
    for seg in flights:
        current.append(seg)
        if not reached_destination and seg.to_airport.code == outbound_to:
            legs.append(current)
            current = []
            reached_destination = True
    if current:
        legs.append(current)
    return legs


def _booking_url(query, offer_flights: list, outbound_to: str) -> str | None:
    try:
        legs = _leg_groups(offer_flights, outbound_to)
        selected_legs = tuple(
            tuple(
                SelectedSegment(
                    from_airport=seg.from_airport.code,
                    departure_date=(
                        f"{seg.departure.date[0]:04d}-{seg.departure.date[1]:02d}-{seg.departure.date[2]:02d}"
                    ),
                    to_airport=seg.to_airport.code,
                    airline_code=seg.airline_code,
                    flight_number=seg.flight_number,
                )
                for seg in leg
            )
            for leg in legs
        )
        return build_booking_url(query, selected_legs)
    except Exception:
        return None


def search(
    from_airport: str,
    to_airport: str,
    depart_date: date,
    return_date: date | None = None,
    proxy: str | None = None,
) -> SearchResult:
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
        results = get_flights(query, shopping=ShoppingOptions(ranking_mode="cheapest"), proxy=proxy)
    except Exception as exc:  # noqa: BLE001 - genuinely want to catch anything here
        message = str(exc).lower()
        status = "blocked" if ("block" in message or "captcha" in message or "403" in message) else "error"
        return SearchResult(status=status, error=str(exc))

    search_url = build_selected_search_url(query)
    if not results:
        return SearchResult(status="empty", search_url=search_url)

    offers = [
        Offer(
            price=float(f.price),
            airline=", ".join(f.airlines),
            booking_url=_booking_url(query, f.flights, to_airport),
        )
        for f in sorted(results, key=lambda f: f.price)
    ]
    return SearchResult(status="ok", offers=offers, search_url=search_url)
