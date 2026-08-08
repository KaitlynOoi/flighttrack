"""Runs the Telegram bot (foreground, polling) and the background scheduler
(a daemon thread) together. Kept separate from the MCP server process since
this one never needs to be reachable from the internet - only outbound to
Telegram and the scrape target."""

import threading

from app.scheduler import run_forever
from app.telegram_bot import build_app

if __name__ == "__main__":
    threading.Thread(target=run_forever, daemon=True).start()
    build_app().run_polling()
