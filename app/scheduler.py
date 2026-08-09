"""The always-on piece. Polls for flights due a check, scrapes them one at
a time with spacing in between (gentler on the source site than firing them
all at once), and alerts on threshold hits.

Run as its own process: `python -m app.scheduler`
"""

import html
import logging
import time

from . import config, db, insights, notify, scraper


def _html_link(url: str, label: str) -> str:
    return f'<a href="{html.escape(url, quote=True)}">{html.escape(label)}</a>'

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scheduler")

POLL_INTERVAL_SECONDS = 5 * 60  # how often we check "is anything due yet"
SPACING_SECONDS = 20  # gap between individual scrape requests in a batch


def check_one(flight: dict) -> None:
    result = scraper.search(
        flight["from_airport"],
        flight["to_airport"],
        flight["depart_date"],
        flight["return_date"],
        proxy=config.SCRAPE_PROXY_URL,
    )
    cheapest = result.cheapest
    db.record_observation(
        flight["id"],
        cheapest.price if cheapest else None,
        cheapest.airline if cheapest else None,
        result.status,
    )
    db.mark_checked(flight["id"])

    if result.status != "ok" or cheapest is None:
        log.warning("scrape %s for flight %s: %s", result.status, flight["id"], result.error or "")
        return

    log.info("flight %s: $%s", flight["id"], cheapest.price)

    threshold = float(flight["threshold_price"])
    under_threshold = [o for o in result.offers if o.price <= threshold]
    if under_threshold and db.should_alert(flight["id"], config.ALERT_COOLDOWN_HOURS):
        history = db.price_history(flight["id"])
        lines = [
            html.escape(
                f"Price drop: {flight['from_airport']} -> {flight['to_airport']} "
                f"on {flight['depart_date']} (your threshold: ${threshold:.0f}):"
            )
        ]
        for offer in under_threshold[:5]:
            label = f"${offer.price:.0f} - {offer.airline}"
            lines.append(_html_link(offer.booking_url, label) if offer.booking_url else html.escape(label))
        if len(under_threshold) > 5:
            lines.append(f"...and {len(under_threshold) - 5} more under threshold.")
        if result.search_url:
            lines.append(_html_link(result.search_url, "See all options"))
        lines.append(html.escape(insights.quick_advice(cheapest.price, threshold, history)))
        text = "\n\n".join(lines)
        try:
            notify.send_telegram_message(flight["telegram_chat_id"], text, parse_mode="HTML")
            db.record_alert(flight["id"], cheapest.price)
        except Exception:
            log.exception("failed to send alert for flight %s", flight["id"])


def run_forever() -> None:
    log.info("scheduler starting, checking every %s minutes", config.CHECK_INTERVAL_MINUTES)
    while True:
        try:
            for flight in db.expire_flights():
                text = (
                    f"Buy-by date passed for #{flight['id']}: {flight['from_airport']} -> "
                    f"{flight['to_airport']} on {flight['depart_date']}. Stopped tracking."
                )
                try:
                    notify.send_telegram_message(flight["telegram_chat_id"], text)
                except Exception:
                    log.exception("failed to send expiry notice for flight %s", flight["id"])

            due = db.due_flights(config.CHECK_INTERVAL_MINUTES)
            log.info("%d flight(s) due", len(due))
            for flight in due:
                try:
                    check_one(flight)
                except Exception:
                    log.exception("error checking flight %s", flight["id"])
                time.sleep(SPACING_SECONDS)
        except Exception:
            log.exception("scheduler loop error")
        time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    run_forever()
