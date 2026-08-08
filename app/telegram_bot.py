"""The onboarding and alert-delivery surface. DM the bot /start to get an
account and a personal MCP connector URL; /track to watch a flight.

Run as its own process: `python -m app.telegram_bot`
"""

import logging
from datetime import date, datetime

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from . import auth, config, db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bot")


def _parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = db.get_or_create_user(update.effective_chat.id, auth.new_token)
    connector_url = f"{config.PUBLIC_MCP_URL}?token={user['api_token']}"
    await update.effective_message.reply_text(
        "You're set up.\n\n"
        "Track a flight:\n"
        "/track FROM TO DEPART_DATE PRICE\n"
        "/track FROM TO DEPART_DATE RETURN_DATE PRICE\n"
        "Add by:YYYY-MM-DD to stop tracking after a deadline, e.g. if you "
        "want to buy before October for a November flight:\n"
        "/track SFO NRT 2026-11-01 800 by:2026-10-01\n"
        "(dates as YYYY-MM-DD, airports as 3-letter codes, e.g. JFK LAX)\n\n"
        "/list - see what you're tracking\n"
        "/stop ID - stop tracking a flight\n\n"
        "To ask Claude about your flights directly, add this as a custom "
        "connector (Settings -> Connectors -> Add custom connector):\n"
        f"{connector_url}\n\n"
        "This URL is personal - don't share it, whoever has it can see and "
        "edit your tracked flights."
    )


async def track(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = list(context.args)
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


def build_app() -> Application:
    app = Application.builder().token(config.TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("track", track))
    app.add_handler(CommandHandler("list", list_flights))
    app.add_handler(CommandHandler("stop", stop))
    return app


if __name__ == "__main__":
    build_app().run_polling()
