"""Secrets & runtime config.

config.json is gitignored and lives outside the repo:
  - locally:  ./config.json  (fallback)
  - on VM:    /etc/job-pipeline/config.json  (preferred)
Override with JSP_CONFIG_PATH. Never commit this file.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_PATHS = [
    os.environ.get("JSP_CONFIG_PATH"),
    "/etc/job-pipeline/config.json",
    str(Path(__file__).resolve().parent / "config.json"),
]


def _load() -> dict:
    for path in DEFAULT_PATHS:
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (json.JSONDecodeError, OSError):
                continue
    return {}


_CFG = _load()

TELEGRAM_BOT_TOKEN: str = os.environ.get("TELEGRAM_BOT_TOKEN", _CFG.get("telegram_bot_token", ""))
GROQ_API_KEY: str = os.environ.get("GROQ_API_KEY", _CFG.get("groq_api_key", ""))
OPENROUTER_API_KEY: str = os.environ.get("OPENROUTER_API_KEY", _CFG.get("openrouter_api_key", ""))
GEMINI_API_KEY: str = os.environ.get("GEMINI_API_KEY", _CFG.get("gemini_api_key", ""))

# Scoring model should be cheap (high volume); tailoring model richer (low volume).
SCORE_MODEL: str = _CFG.get("score_model", "openai/gpt-oss-20b")
TAILOR_MODEL: str = _CFG.get("tailor_model", "openai/gpt-oss-120b")
# Fallback providers for scoring (used when the previous one is rate-limited):
# 'openrouter/free' is OpenRouter's auto-router across all live :free models —
# survives their constant free-tier churn better than any hardcoded model ID.
OPENROUTER_MODEL: str = _CFG.get("openrouter_model", "openrouter/free")
GEMINI_MODEL: str = _CFG.get("gemini_model", "gemini-3.6-flash")

# Delivery pacing: max alerts sent per worker cycle (Telegram is lenient but be polite).
MAX_DELIVERIES_PER_CYCLE: int = int(_CFG.get("max_deliveries_per_cycle", 25))

# Scrape politeness
SCRAPE_RESULTS_PER_SITE: int = int(_CFG.get("scrape_results_per_site", 20))
SCRAPE_HOURS_OLD: int = int(_CFG.get("scrape_hours_old", 72))
SCRAPE_INTERVAL_MIN: int = int(_CFG.get("scrape_interval_min", 15))

# Public base URL of the web app (e.g. "http://<vm-ip>:8000"). When set,
# Telegram "Apply" buttons route through /r/{user_job_id} so clicks are tracked
# (Events) and affiliate params can be appended per source. Empty = direct links.
# Precedence: JSP_PUBLIC_BASE_URL env (set by deploy) > config.json "public_base_url".
# MUST be the public :443 URL (Cloudflare-proxied), never the :8000 dev port —
# otherwise Telegram "Apply" buttons link to a port Cloudflare doesn't proxy.
PUBLIC_BASE_URL: str = os.environ.get("JSP_PUBLIC_BASE_URL", _CFG.get("public_base_url", "")).rstrip("/")

# Affiliate parameter registry: source name -> query params appended by the
# /r/ gateway when redirecting to that source's postings. Keyless by default —
# adding an entry here activates monetization for that source with zero code
# changes. Sources present in this registry also get the <=1-per-digest mix cap
# (affiliate listings must never dominate a digest).
AFFILIATE_PARAMS: dict[str, dict] = _CFG.get("affiliate_params", {})

# Ops access: comma-separated Telegram user IDs allowed to use /version /health /scan.
# Empty list = gating inactive until admin_telegram_id is set via env var or config.json.
# Env var overrides config file:
ADMIN_TELEGRAM_IDS: list[str] = [
    s.strip() for s in (str(os.environ.get("ADMIN_TELEGRAM_ID", _CFG.get("admin_telegram_id", "")))).split(",") if s.strip()
]

# Free-tier keyed job APIs (activate by adding keys to config.json — zero code changes):
#   findwork: request token at https://findwork.dev/api/ (free, email signup)
FINDWORK_API_KEY: str = os.environ.get("FINDWORK_API_KEY", _CFG.get("findwork_api_key", ""))
#   usajobs: register at https://developer.usajobs.gov (free) — key + account email both required
USAJOBS_API_KEY: str = os.environ.get("USAJOBS_API_KEY", _CFG.get("usajobs_api_key", ""))
USAJOBS_EMAIL: str = os.environ.get("USAJOBS_EMAIL", _CFG.get("usajobs_email", ""))
#   jooble: register at https://jooble.org/api/ (free, CPC publisher program)
JOOBLE_API_KEY: str = os.environ.get("JOOBLE_API_KEY", _CFG.get("jooble_api_key", ""))

# Source-health alerting (worker.check_source_health):
HEALTH_FAIL_THRESHOLD: int = int(_CFG.get("health_fail_threshold", 3))     # consecutive errors before alerting
HEALTH_ROT_RUNS: int = int(_CFG.get("health_rot_runs", 5))                 # consecutive zero-yield runs before warning
HEALTH_ALERT_COOLDOWN_H: int = int(_CFG.get("health_alert_cooldown_h", 24))  # min hours between alert messages


def require_secrets() -> None:
    missing = [n for n, v in (("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN),) if not v]
    if missing:
        raise RuntimeError(f"Missing required secrets: {', '.join(missing)}")


if __name__ == "__main__":
    print("Telegram token set:", bool(TELEGRAM_BOT_TOKEN))
    print("Groq key set:", bool(GROQ_API_KEY))
