"""The always-on piece. Polls for flights due a check, scrapes them one at
a time with spacing in between (gentler on the source site than firing them
all at once), and alerts on threshold hits.

Run as its own process: `python -m app.scheduler`
"""

import logging
import time

from . import config, db, notify, scraper

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scheduler")

POLL_INTERVAL_SECONDS = 5 * 60  # how often we check "is anything due yet"
SPACING_SECONDS = 20  # gap between individual scrape requests in a batch


def check_one(flight: dict) -> None:
    result = scraper.fetch_price(
        flight["from_airport"], flight["to_airport"], flight["depart_date"], flight["return_date"]
    )
    db.record_observation(flight["id"], result.price, result.airline, result.status)
    db.mark_checked(flight["id"])

    if result.status != "ok":
        log.warning("scrape %s for flight %s: %s", result.status, flight["id"], result.error or "")
        return

    log.info("flight %s: $%s", flight["id"], result.price)

    threshold = float(flight["threshold_price"])
    if result.price is not None and result.price <= threshold and db.should_alert(
        flight["id"], config.ALERT_COOLDOWN_HOURS
    ):
        text = (
            f"Price drop: {flight['from_airport']} -> {flight['to_airport']} "
            f"on {flight['depart_date']} is now ${result.price:.0f} "
            f"(your threshold: ${threshold:.0f}, {result.airline})."
        )
        try:
            notify.send_telegram_message(flight["telegram_chat_id"], text)
            db.record_alert(flight["id"], result.price)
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
