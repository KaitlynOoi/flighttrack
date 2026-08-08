import httpx

from . import config

API_BASE = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}"


def send_telegram_message(chat_id: int, text: str) -> None:
    """Called from the scheduler process, independent of the bot's own
    polling loop, so an alert can go out even if that loop is busy."""
    resp = httpx.post(f"{API_BASE}/sendMessage", json={"chat_id": chat_id, "text": text}, timeout=10)
    resp.raise_for_status()
