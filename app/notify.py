import httpx

from . import config

API_BASE = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}"


def send_telegram_message(chat_id: int, text: str, parse_mode: str | None = None) -> None:
    """Called from the scheduler process, independent of the bot's own
    polling loop, so an alert can go out even if that loop is busy."""
    payload = {"chat_id": chat_id, "text": text}
    if parse_mode:
        payload["parse_mode"] = parse_mode
    resp = httpx.post(f"{API_BASE}/sendMessage", json=payload, timeout=10)
    resp.raise_for_status()
