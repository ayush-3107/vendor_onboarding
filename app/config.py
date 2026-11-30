import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DB_PATH = os.getenv("DB_PATH", str(BASE_DIR / "data" / "app.db"))
FIXTURES_DIR = BASE_DIR / "fixtures"
STATIC_DIR = BASE_DIR / "static"
RULES_DIR = BASE_DIR / "app" / "rules"
WATCHLIST_PATH = BASE_DIR / "data" / "watchlist_mock.csv"
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", str(BASE_DIR / "data" / "uploads")))
SAMPLE_DOCS_DIR = BASE_DIR / "fixtures" / "docs"
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "5"))
UPLOAD_TTL_HOURS = int(os.getenv("UPLOAD_TTL_HOURS", "72"))  # old uploaded files are deleted at startup

# Public-link protections. A limit of 0 disables that limiter.
RATE_SUBMISSIONS_PER_HOUR = int(os.getenv("RATE_SUBMISSIONS_PER_HOUR", "60"))        # per visitor address
RATE_UPLOADS_PER_HOUR = int(os.getenv("RATE_UPLOADS_PER_HOUR", "120"))               # per visitor address
GLOBAL_SUBMISSIONS_PER_HOUR = int(os.getenv("GLOBAL_SUBMISSIONS_PER_HOUR", "600"))   # whole server: caps Gemini use
GLOBAL_UPLOADS_PER_HOUR = int(os.getenv("GLOBAL_UPLOADS_PER_HOUR", "1200"))
ENABLE_RESET = os.getenv("ENABLE_RESET", "true").lower() not in ("0", "false", "no", "off")
RESET_TOKEN = os.getenv("RESET_TOKEN", "")  # if set, resetting demo data requires this token

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
# gemini-3.8-flash is the current Flash model. Set GEMINI_MODEL=gemini-2.5-flash to use 2.5 Flash instead.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
GEMINI_FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-2.5-flash")  # tried if the primary keeps failing
GEMINI_RETRIES = int(os.getenv("GEMINI_RETRIES", "2"))              # extra attempts per model on 503/429/timeouts
GEMINI_RETRY_DELAY_S = float(os.getenv("GEMINI_RETRY_DELAY_S", "1.5"))
GEMINI_TIMEOUT_MS = int(os.getenv("GEMINI_TIMEOUT_MS", "25000"))
# The SDK's default is "v1", which rejects system instructions and JSON mode. "v1beta" supports both.
GEMINI_API_VERSION = os.getenv("GEMINI_API_VERSION", "v1beta")

# Multiplier for the pacing delays that make the live run view readable. 0 = no delay (tests).
STEP_DELAY_SCALE = float(os.getenv("STEP_DELAY_SCALE", "1.0"))