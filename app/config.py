import os

from dotenv import load_dotenv

load_dotenv()

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
DATABASE_URL = os.environ["DATABASE_URL"]
CHECK_INTERVAL_MINUTES = int(os.environ.get("CHECK_INTERVAL_MINUTES", "180"))
ALERT_COOLDOWN_HOURS = int(os.environ.get("ALERT_COOLDOWN_HOURS", "24"))
PUBLIC_MCP_URL = os.environ.get("PUBLIC_MCP_URL", "http://localhost:8000/mcp")

# Optional rotating-proxy URL for scrape requests, e.g.
# http://user:pass@gw.provider.com:port - a residential/rotating proxy
# service, not a consumer VPN. Leave unset to scrape directly.
SCRAPE_PROXY_URL = os.environ.get("SCRAPE_PROXY_URL") or None
