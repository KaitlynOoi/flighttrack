"""Remote MCP server. Each friend gets their own connector URL of the form
`{PUBLIC_MCP_URL}?token=THEIR_TOKEN` (handed out by the Telegram bot's
/start command) - the token scopes every tool call to their own tracked
flights. This is deliberately not the SDK's OAuth machinery: standing up a
full authorization server is overkill for a handful of friends, and a
token riding in the URL works with any MCP client today, rather than
depending on Claude's still-rolling-out custom-header auth option.

Run as its own process: `python -m app.mcp_server` (serves on :8000, put a
reverse proxy with a real TLS cert in front of it for production - see
README).
"""

from collections import defaultdict
from datetime import datetime

from mcp.server.mcpserver import Context, MCPServer

from . import db

server = MCPServer(
    name="flighttrack",
    instructions=(
        "Tools for tracking flight prices and getting alerts. Every tool "
        "call is scoped to the caller's own tracked flights via their "
        "connector token."
    ),
)


def _authed_user(ctx: Context) -> dict:
    token = None
    request = ctx.request_context.request
    if request is not None and hasattr(request, "query_params"):
        token = request.query_params.get("token")
    if not token and ctx.headers:
        auth_header = ctx.headers.get("authorization")
        if auth_header and auth_header.lower().startswith("bearer "):
            token = auth_header.split(" ", 1)[1]
    if not token:
        raise ValueError(
            "No token on this request. Use the personal connector URL the "
            "Telegram bot gave you after /start, not a bare URL."
        )
    user = db.get_user_by_token(token)
    if not user:
        raise ValueError("Invalid token.")
    return user


def _owned_flight(user: dict, flight_id: int) -> dict:
    match = next((f for f in db.list_tracked_flights(user["id"]) if f["id"] == flight_id), None)
    if not match:
        raise ValueError(f"No tracked flight #{flight_id} on this account.")
    return match


@server.tool()
def track_flight(
    from_airport: str,
    to_airport: str,
    depart_date: str,
    threshold_price: float,
    ctx: Context,
    return_date: str | None = None,
    buy_by_date: str | None = None,
) -> str:
    """Start tracking a flight. Dates as YYYY-MM-DD, airports as 3-letter
    IATA codes. Alerts fire the first time the price is at or below
    threshold_price. If buy_by_date is set, tracking automatically stops
    after that date even if no alert has fired - useful for setting a
    decision deadline well before the flight itself."""
    user = _authed_user(ctx)
    d = datetime.strptime(depart_date, "%Y-%m-%d").date()
    r = datetime.strptime(return_date, "%Y-%m-%d").date() if return_date else None
    b = datetime.strptime(buy_by_date, "%Y-%m-%d").date() if buy_by_date else None
    if b and b >= d:
        raise ValueError("buy_by_date must be before depart_date.")
    flight_id = db.add_tracked_flight(user["id"], from_airport.upper(), to_airport.upper(), d, r, threshold_price, b)
    reply = (
        f"Tracking #{flight_id}: {from_airport.upper()} -> {to_airport.upper()} "
        f"on {depart_date}, alert at or below ${threshold_price:.0f}."
    )
    if b:
        reply += f" Stops tracking after {buy_by_date} if no alert has fired."
    return reply


@server.tool()
def list_my_flights(ctx: Context) -> str:
    """List every flight the caller is tracking, active or stopped."""
    user = _authed_user(ctx)
    flights = db.list_tracked_flights(user["id"])
    if not flights:
        return "No flights tracked yet."
    lines = []
    for f in flights:
        status = "active" if f["active"] else "stopped"
        trip = f"{f['from_airport']} -> {f['to_airport']} on {f['depart_date']}"
        if f["return_date"]:
            trip += f" (return {f['return_date']})"
        line = f"#{f['id']} [{status}] {trip}, threshold ${float(f['threshold_price']):.0f}"
        if f["buy_by_date"]:
            line += f", by {f['buy_by_date']}"
        lines.append(line)
    return "\n".join(lines)


@server.tool()
def get_price_history(flight_id: int, ctx: Context) -> str:
    """Raw price observations collected so far for one tracked flight."""
    user = _authed_user(ctx)
    _owned_flight(user, flight_id)
    history = db.price_history(flight_id)
    if not history:
        return "No successful observations yet - the first scrape hasn't landed."
    return "\n".join(
        f"{h['observed_at']:%Y-%m-%d %H:%M UTC}  ${float(h['price']):.0f}  {h['airline'] or ''}".rstrip()
        for h in history
    )


@server.tool()
def get_recommendation(flight_id: int, ctx: Context) -> str:
    """Best-effort buy-timing read on one tracked flight, based only on
    that flight's own observed price history (not general market data)."""
    user = _authed_user(ctx)
    _owned_flight(user, flight_id)
    history = db.price_history(flight_id, limit=1000)
    if len(history) < 5:
        return (
            "Not enough price history yet for a meaningful read - check back "
            "after a week or two of monitoring."
        )

    by_weekday: dict[str, list[float]] = defaultdict(list)
    for h in history:
        by_weekday[h["observed_at"].strftime("%A")].append(float(h["price"]))
    weekday_avgs = {day: sum(prices) / len(prices) for day, prices in by_weekday.items()}
    best_day = min(weekday_avgs, key=weekday_avgs.get)

    prices = [float(h["price"]) for h in history]
    cheapest, average = min(prices), sum(prices) / len(prices)

    return (
        f"From {len(history)} observations: cheapest seen ${cheapest:.0f}, "
        f"average ${average:.0f}. Prices have tended lowest on {best_day}s "
        f"(avg ${weekday_avgs[best_day]:.0f}) among the days you've checked so far. "
        "This is drawn only from this flight's own history, so it gets more "
        "reliable the longer it's been tracked."
    )


@server.tool()
def stop_tracking(flight_id: int, ctx: Context) -> str:
    """Stop tracking a flight."""
    user = _authed_user(ctx)
    ok = db.stop_tracking(user["id"], flight_id)
    return "Stopped tracking." if ok else f"No tracked flight #{flight_id} on this account."


app = server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, host="0.0.0.0")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
