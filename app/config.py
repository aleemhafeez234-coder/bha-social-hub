"""All settings come from environment variables (set them on your hosting dashboard)."""
import os
import secrets


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# Public address of this server, e.g. https://bha-social.onrender.com  (no trailing slash)
# (Render fills RENDER_EXTERNAL_URL in automatically, so you normally don't need to set this.)
BASE_URL = (_env("BASE_URL") or _env("RENDER_EXTERNAL_URL") or "http://localhost:8000").rstrip("/")

# Secret part of the Claude connector URL:  {BASE_URL}/mcp/{CONNECTOR_SECRET}
CONNECTOR_SECRET = _env("CONNECTOR_SECRET") or secrets.token_urlsafe(24)

# Password for the dashboard page (username is always "admin").
# If not set here, you create it on the dashboard the first time you open it.
DASHBOARD_PASSWORD = _env("DASHBOARD_PASSWORD")

# App keys that can also be entered on the dashboard's Settings page (saved in the database).
EDITABLE_SETTINGS = [
    ("META_APP_ID", "Meta App ID", False), ("META_APP_SECRET", "Meta App Secret", True),
    ("GOOGLE_CLIENT_ID", "Google Client ID", False), ("GOOGLE_CLIENT_SECRET", "Google Client Secret", True),
    ("TIKTOK_CLIENT_KEY", "TikTok Client Key", False), ("TIKTOK_CLIENT_SECRET", "TikTok Client Secret", True),
    ("TIKTOK_PRIVACY", "TikTok posting mode (SELF_ONLY until TikTok approves, then PUBLIC_TO_EVERYONE)", False),
]

# Where the database and uploaded media live (use a persistent disk in production)
DATA_DIR = _env("DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))

# Your local time zone - used for scheduling and "best time" analysis
TIMEZONE = _env("TIMEZONE", "Asia/Karachi")

# --- Meta (Facebook Page + Instagram) ---
META_APP_ID = _env("META_APP_ID")
META_APP_SECRET = _env("META_APP_SECRET")
META_GRAPH_VERSION = _env("META_GRAPH_VERSION", "v21.0")

# --- TikTok ---
TIKTOK_CLIENT_KEY = _env("TIKTOK_CLIENT_KEY")
TIKTOK_CLIENT_SECRET = _env("TIKTOK_CLIENT_SECRET")
# Until TikTok audits your app, posts can only be private ("SELF_ONLY").
# After approval set this to PUBLIC_TO_EVERYONE.
TIKTOK_PRIVACY = _env("TIKTOK_PRIVACY", "SELF_ONLY")

# --- Google / YouTube ---
GOOGLE_CLIENT_ID = _env("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = _env("GOOGLE_CLIENT_SECRET")

os.makedirs(DATA_DIR, exist_ok=True)
MEDIA_DIR = os.path.join(DATA_DIR, "media")
os.makedirs(MEDIA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "connector.db")


def redirect_uri(platform: str) -> str:
    return f"{BASE_URL}/oauth/{platform}/callback"
