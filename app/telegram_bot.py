"""The onboarding and alert-delivery surface. DM the bot /start to get an
account and a personal MCP connector URL; /track to watch a flight - either
as a one-liner for quick use, or as a guided conversation if you send it
with no arguments.

Run as its own process: `python -m app.telegram_bot`
"""

import asyncio
import calendar
import logging
from datetime import date, datetime

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    PicklePersistence,
    filters,
)

from . import auth, config, db, insights, scraper

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bot")

ROUTE, THRESHOLD, BUYBY = range(3)
_MONTH_NUMBERS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}


def _parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = db.get_or_create_user(update.effective_chat.id, auth.new_token)
    connector_url = f"{config.PUBLIC_MCP_URL}?token={user['api_token']}"
    await update.effective_message.reply_text(
        "You're set up.\n\n"
        "Track a flight:\n"
        "/track - walks you through it step by step, showing today's price first\n"
        "/track FROM TO DEPART_DATE [RETURN_DATE] PRICE [by:YYYY-MM-DD] - one-liner "
        "for quick use, by: sets an optional buy-by deadline\n\n"
        "/list - see what you're tracking\n"
        "/stop ID - stop tracking a flight\n\n"
        "To ask Claude about your flights directly, add this as a custom "
        "connector (Settings -> Connectors -> Add custom connector):\n"
        f"{connector_url}\n\n"
        "This URL is personal - don't share it, whoever has it can see and "
        "edit your tracked flights."
    )


async def _track_from_args(update: Update, args: list[str]) -> None:
    usage = (
        "Usage: /track FROM TO DEPART_DATE [RETURN_DATE] PRICE [by:BUY_BY_DATE]  "
        "(e.g. /track JFK LAX 2026-11-20 350 by:2026-10-01)"
    )

    buy_by_date = None
    by_tokens = [a for a in args if a.lower().startswith("by:")]
    if by_tokens:
        args.remove(by_tokens[0])
        try:
            buy_by_date = _parse_date(by_tokens[0][3:])
        except ValueError:
            await update.effective_message.reply_text(f"Couldn't parse the by: date. {usage}")
            return

    if len(args) not in (4, 5):
        await update.effective_message.reply_text(usage)
        return

    try:
        from_airport, to_airport = args[0].upper(), args[1].upper()
        depart_date = _parse_date(args[2])
        if len(args) == 5:
            return_date = _parse_date(args[3])
            price = float(args[4])
        else:
            return_date = None
            price = float(args[3])
    except ValueError:
        await update.effective_message.reply_text(f"Couldn't parse that. {usage}")
        return

    if buy_by_date and buy_by_date >= depart_date:
        await update.effective_message.reply_text("by: date should be before the departure date.")
        return

    user = db.get_or_create_user(update.effective_chat.id, auth.new_token)
    flight_id = db.add_tracked_flight(
        user["id"], from_airport, to_airport, depart_date, return_date, price, buy_by_date
    )
    reply = (
        f"Tracking #{flight_id}: {from_airport} -> {to_airport} on {depart_date}, "
        f"alert below ${price:.0f}. First check within {config.CHECK_INTERVAL_MINUTES} minutes."
    )
    if buy_by_date:
        reply += f" Stops tracking after {buy_by_date} if no alert has fired."
    await update.effective_message.reply_text(reply)


async def track(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if context.args:
        await _track_from_args(update, list(context.args))
        return ConversationHandler.END

    await update.effective_message.reply_text(
        "Let's set up a flight to track.\n"
        "Send: FROM TO DEPART_DATE [RETURN_DATE]\n"
        "(3-letter airport codes, dates as YYYY-MM-DD)\n"
        "e.g. SFO NRT 2026-11-01 2026-11-10\n\n"
        "/cancel anytime to stop."
    )
    return ROUTE


async def route_step(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    parts = update.effective_message.text.split()
    if len(parts) not in (3, 4):
        await update.effective_message.reply_text(
            "Send FROM TO DEPART_DATE [RETURN_DATE], e.g. SFO NRT 2026-11-01. /cancel to stop."
        )
        return ROUTE

    try:
        from_airport, to_airport = parts[0].upper(), parts[1].upper()
        depart_date = _parse_date(parts[2])
        return_date = _parse_date(parts[3]) if len(parts) == 4 else None
    except ValueError:
        await update.effective_message.reply_text(
            "Couldn't parse those dates (use YYYY-MM-DD). /cancel to stop."
        )
        return ROUTE

    route = {
        "from_airport": from_airport,
        "to_airport": to_airport,
        "depart_date": depart_date,
        "return_date": return_date,
        "scraped_price": None,
    }
    context.user_data["route"] = route

    await update.effective_message.reply_text("Searching current prices, one sec...")
    try:
        result = await asyncio.to_thread(
            scraper.search, from_airport, to_airport, depart_date, return_date, config.SCRAPE_PROXY_URL
        )
    except Exception:
        log.exception("live search failed for %s->%s", from_airport, to_airport)
        await update.effective_message.reply_text(
            "Something went wrong searching that route. I can still track it - "
            "what's your alert threshold? Reply with a number, or /cancel to stop."
        )
        return THRESHOLD

    if result.status == "empty":
        del context.user_data["route"]
        await update.effective_message.reply_text(
            "No flights found for that route - double check the airport codes "
            "(e.g. Penang is PEN, not PNG) and the dates, then send it again: "
            "FROM TO DEPART_DATE [RETURN_DATE], or /cancel to stop."
        )
        return ROUTE

    if result.status != "ok" or not result.cheapest:
        await update.effective_message.reply_text(
            f"Couldn't get a live price right now ({result.status}). I can still track it - "
            "what's your alert threshold? Reply with a number, or /cancel to stop."
        )
        return THRESHOLD

    cheapest = result.cheapest
    route["scraped_price"] = cheapest.price
    await update.effective_message.reply_text(
        f"Current cheapest: ${cheapest.price:.0f} on {cheapest.airline}.\n\n"
        "What's your alert threshold - tell me when the price is at or below what amount? "
        "Reply with a number, or /cancel to stop."
    )
    return THRESHOLD


async def threshold_step(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    try:
        price = float(update.effective_message.text.strip())
    except ValueError:
        await update.effective_message.reply_text(
            "That doesn't look like a number. Reply with your threshold price, or /cancel."
        )
        return THRESHOLD

    context.user_data["threshold"] = price
    await update.effective_message.reply_text(
        "Any buy-by deadline? Reply with a date (YYYY-MM-DD) or a month name (e.g. \"october\"), "
        "or 'none' if there isn't one."
    )
    return BUYBY


async def buyby_step(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if "route" not in context.user_data or "threshold" not in context.user_data:
        await update.effective_message.reply_text("Lost track of that conversation - send /track to start again.")
        return ConversationHandler.END

    text = update.effective_message.text.strip().lower()
    route = context.user_data["route"]
    buy_by_date = None

    if text not in ("none", "skip", "no"):
        if text in _MONTH_NUMBERS:
            month = _MONTH_NUMBERS[text]
            last_day = calendar.monthrange(route["depart_date"].year, month)[1]
            buy_by_date = date(route["depart_date"].year, month, last_day)
        else:
            try:
                buy_by_date = _parse_date(text)
            except ValueError:
                await update.effective_message.reply_text(
                    "Couldn't parse that - use YYYY-MM-DD, a month name, or 'none'."
                )
                return BUYBY

        if buy_by_date >= route["depart_date"]:
            await update.effective_message.reply_text(
                "That's on or after the departure date - pick something earlier, or 'none'."
            )
            return BUYBY

    threshold = context.user_data["threshold"]
    user = db.get_or_create_user(update.effective_chat.id, auth.new_token)
    flight_id = db.add_tracked_flight(
        user["id"],
        route["from_airport"],
        route["to_airport"],
        route["depart_date"],
        route["return_date"],
        threshold,
        buy_by_date,
    )

    reply = (
        f"Tracking #{flight_id}: {route['from_airport']} -> {route['to_airport']} "
        f"on {route['depart_date']}, alert below ${threshold:.0f}."
    )
    if buy_by_date:
        reply += f" Stops tracking after {buy_by_date} if no alert has fired."
    if route["scraped_price"] is not None:
        reply += f"\n\n{insights.quick_advice(route['scraped_price'], threshold, [])}"
    await update.effective_message.reply_text(reply)

    context.user_data.clear()
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await update.effective_message.reply_text("Cancelled.")
    return ConversationHandler.END


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.exception("unhandled error processing update %s", update, exc_info=context.error)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "Something went wrong on my end - try again, or /cancel if you were mid-command."
            )
        except Exception:
            log.exception("failed to notify user after handler error")


async def list_flights(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = db.get_or_create_user(update.effective_chat.id, auth.new_token)
    flights = db.list_tracked_flights(user["id"])
    if not flights:
        await update.effective_message.reply_text("Nothing tracked yet. Try /track FROM TO DEPART_DATE PRICE")
        return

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
    await update.effective_message.reply_text("\n".join(lines))


async def stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.effective_message.reply_text("Usage: /stop ID  (get the ID from /list)")
        return
    try:
        flight_id = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text("ID should be a number, see /list")
        return

    user = db.get_or_create_user(update.effective_chat.id, auth.new_token)
    ok = db.stop_tracking(user["id"], flight_id)
    await update.effective_message.reply_text("Stopped." if ok else "Couldn't find that flight ID under your account.")


async def unrecognized(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Catches anything that didn't match a command or an active conversation
    step - most commonly a reply to a /track conversation whose state was
    lost (e.g. the bot restarted mid-conversation). Without this, such
    messages get no reply at all, which looks like the bot is broken."""
    await update.effective_message.reply_text(
        "Didn't catch that. Send /track to add a flight, /list to see what "
        "you're tracking, or /start for a refresher."
    )


def build_app() -> Application:
    persistence = PicklePersistence(filepath="state/bot_persistence.pickle")
    app = Application.builder().token(config.TELEGRAM_BOT_TOKEN).persistence(persistence).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(
        ConversationHandler(
            entry_points=[CommandHandler("track", track)],
            states={
                ROUTE: [MessageHandler(filters.TEXT & ~filters.COMMAND, route_step)],
                THRESHOLD: [MessageHandler(filters.TEXT & ~filters.COMMAND, threshold_step)],
                BUYBY: [MessageHandler(filters.TEXT & ~filters.COMMAND, buyby_step)],
            },
            fallbacks=[CommandHandler("cancel", cancel)],
            name="track_conversation",
            persistent=True,
        )
    )
    app.add_handler(CommandHandler("list", list_flights))
    app.add_handler(CommandHandler("stop", stop))
    # Registered last in the same group: only runs when nothing above matched.
    app.add_handler(MessageHandler(filters.ALL, unrecognized))
    app.add_error_handler(on_error)
    return app


if __name__ == "__main__":
    build_app().run_polling()
