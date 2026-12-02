"""The signed-in user for this browser session.

Without an ``[auth]`` section in the Streamlit secrets, WaterBid runs as a
single-user app (your own computer) with every feature. With one, visitors
sign in through the configured provider (Auth0 offers Google, Microsoft, and
email/password on one page) and each account has its own data.
"""

from __future__ import annotations

import logging

import streamlit as st

from waterbid import accounts, billing, db
from waterbid.accounts import User

log = logging.getLogger(__name__)


def auth_provider() -> str | None:
    """The provider name for ``st.login`` ("" for the default section), or None if sign-in is off."""
    try:
        auth = st.secrets.get("auth")
    except Exception:
        return None
    if not auth:
        return None
    named = [key for key, value in auth.items() if hasattr(value, "items")]
    return named[0] if named else ""


def accounts_enabled() -> bool:
    return auth_provider() is not None


def current_user() -> User | None:
    """The account using this session, or None for a signed-out visitor."""
    if not accounts_enabled():
        return accounts.LOCAL
    if not getattr(st.user, "is_logged_in", False):
        st.session_state.pop("_user", None)
        return None
    claims = st.user.to_dict()
    cached = st.session_state.get("_user")
    if cached is not None and cached.user_id == claims.get("sub"):
        return cached
    try:
        user = accounts.from_claims(claims)
        row = db.get_user(user.user_id)
        plan = billing.current_plan(row)
        if plan != user.plan:
            user = accounts.from_row({**row, "plan": plan})
    except ValueError as error:
        st.error(str(error))
        return None
    st.session_state["_user"] = user
    return user


def refresh_user() -> None:
    """Forget the cached account so the next call reloads it (after checkout or plan changes)."""
    st.session_state.pop("_user", None)


def sign_in_button(label: str = "Sign in", key: str = "sign_in") -> None:
    provider = auth_provider()
    if provider is None:
        return
    if st.button(label, type="primary", icon=":material/login:", key=key):
        if provider:
            st.login(provider)
        else:
            st.login()


def require_user(reason: str) -> User | None:
    """Return the user, or show a sign-in prompt explaining why one is needed."""
    user = current_user()
    if user is None:
        with st.container(border=True):
            st.markdown(f"**Sign in to {reason}.**")
            st.caption("Accounts are free. Sign in with Google, Microsoft, or your email address.")
            sign_in_button(key=f"sign_in_{reason[:20]}")
    return user


def pro_upsell(feature: str) -> None:
    with st.container(border=True):
        st.markdown(f"**{feature} is part of WaterBid Pro** ({accounts.PRO_PRICE}).")
        for item in accounts.PRO_FEATURES:
            st.markdown(f"- {item}")
        from ui import navigation

        st.page_link(navigation.PAGES["account"], label="Upgrade on your Account page", icon=":material/upgrade:")
