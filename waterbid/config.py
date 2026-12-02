"""Paths, tunable constants, and secret lookup."""

from __future__ import annotations

import os
import sys
import tomllib
from pathlib import Path

from waterbid import __version__

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("WATERBID_DATA_DIR", PROJECT_DIR / "data"))
DB_PATH = Path(os.environ.get("WATERBID_DB", DATA_DIR / "waterbid_data.sqlite3"))
SECRETS_PATH = PROJECT_DIR / ".streamlit" / "secrets.toml"

USER_AGENT = f"WaterBid/{__version__}"
DISPLAY_TIMEZONE = "America/New_York"

# A watchlisted record is only trusted for deadline verification when it was
# collected within this window.
RECORD_FRESHNESS_HOURS = 48

# Source refresh age bands used by the health panel.
REFRESH_CURRENT_HOURS = 24
REFRESH_AGING_HOURS = 72


def database_url() -> str | None:
    """Postgres connection string for the hosted, multi-user deployment, if configured."""
    return get_secret("DATABASE_URL")


def get_secret(name: str) -> str | None:
    """Look up a secret from the environment, then Streamlit secrets.

    Environment variables win so that scheduled jobs and CI can inject keys
    without a secrets file.
    """
    value = _unquote(os.environ.get(name, ""))
    if value:
        return value

    if SECRETS_PATH.exists():
        try:
            with SECRETS_PATH.open("rb") as handle:
                value = str(tomllib.load(handle).get(name) or "").strip()
        except (OSError, tomllib.TOMLDecodeError):
            value = ""
        if value:
            return value

    # On Streamlit Community Cloud secrets are only reachable through st.secrets.
    if "streamlit" in sys.modules:
        try:
            import streamlit as st

            value = str(st.secrets.get(name) or "").strip()
        except Exception:
            value = ""
        if value:
            return value

    return None


def _unquote(value: str) -> str:
    """Trim whitespace and one pair of wrapping quotes, a common copy-paste slip in CI secrets."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    return value
