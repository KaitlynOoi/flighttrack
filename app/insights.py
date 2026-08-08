"""Rule-based price commentary drawn only from a flight's own observed
history - no LLM involved. Shared by the Telegram bot, scheduler alerts,
and the MCP get_recommendation tool so the three surfaces don't drift."""

from collections import defaultdict


def recommendation_text(history: list[dict]) -> str:
    """Longer-form read for /list-style or on-demand use."""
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


def quick_advice(price: float, threshold: float, history: list[dict]) -> str:
    """One-line verdict attached to /track confirmations and alerts."""
    if price <= threshold:
        return "At or below your target - a fair time to buy if the itinerary works."
    if not history:
        return f"${price - threshold:.0f} above your target so far; first look at this route."

    prices = [float(h["price"]) for h in history]
    cheapest, average = min(prices), sum(prices) / len(prices)
    if price <= cheapest * 1.05:
        return "Near the cheapest this route has shown - a fair price if you don't want to keep waiting."
    if price <= average:
        return "Below the average seen for this route so far - reasonable, though it may still drop further."
    return "Above the average seen for this route - probably worth waiting unless your buy-by date is close."
