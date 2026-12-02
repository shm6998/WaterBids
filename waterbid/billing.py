"""Pro subscriptions through Stripe Checkout and the Stripe customer portal.

No webhook endpoint is needed: after checkout Stripe returns the customer to
WaterBid with a session ID, which is verified against the signed-in account,
and the subscription status is re-checked periodically from Stripe's API.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlparse, urlunparse

from waterbid import config, db
from waterbid.accounts import FREE, PRO, User
from waterbid.validation import parse_datetime, to_utc

ACTIVE_STATUSES = {"active", "trialing", "past_due"}  # past_due keeps access during Stripe's retry period
PLAN_RECHECK = timedelta(hours=6)


class BillingError(RuntimeError):
    """Stripe is not configured or a billing request failed. Messages are safe to show."""


def configured() -> bool:
    return bool(config.get_secret("STRIPE_SECRET_KEY") and config.get_secret("STRIPE_PRICE_ID"))


def _client():
    key = config.get_secret("STRIPE_SECRET_KEY")
    if not key:
        raise BillingError("Billing is not set up yet.")
    import stripe

    return stripe.StripeClient(key)


def checkout_url(user: User, return_url: str) -> str:
    """A Stripe Checkout page for the Pro subscription, tied to this account."""
    if not user.email:
        raise BillingError("Your account needs an email address before you can subscribe.")
    params = {
        "mode": "subscription",
        "line_items": [{"price": config.get_secret("STRIPE_PRICE_ID"), "quantity": 1}],
        "client_reference_id": user.user_id,
        "success_url": _with_query(return_url, checkout="{CHECKOUT_SESSION_ID}"),
        "cancel_url": _with_query(return_url, checkout="cancelled"),
        "allow_promotion_codes": True,
    }
    if user.stripe_customer_id:
        params["customer"] = user.stripe_customer_id
    else:
        params["customer_email"] = user.email
    try:
        session = _client().v1.checkout.sessions.create(params=params)
    except Exception as error:  # Stripe raises many error types; none are safe to display raw
        raise BillingError("Could not start checkout. Please try again.") from error
    return session.url


def complete_checkout(user: User, session_id: str) -> bool:
    """Link a finished checkout to the account. Returns True if Pro is now active."""
    if not session_id.startswith("cs_"):
        return False
    try:
        session = _client().v1.checkout.sessions.retrieve(session_id)
    except Exception as error:
        raise BillingError("Could not confirm the payment with Stripe.") from error
    # The session must belong to this account; otherwise a shared link could grant Pro to someone else.
    if session.client_reference_id != user.user_id or session.status != "complete" or not session.customer:
        return False
    customer = session.customer if isinstance(session.customer, str) else session.customer.id
    db.set_stripe_customer(user.user_id, customer)
    return refresh_plan(user.user_id, customer) == PRO


def refresh_plan(user_id: str, customer_id: str | None) -> str:
    """Ask Stripe whether the customer has an active subscription, and store the answer."""
    plan = FREE
    if customer_id:
        try:
            subscriptions = _client().v1.subscriptions.list(params={"customer": customer_id, "status": "all",
                                                                     "limit": 20})
        except Exception as error:
            raise BillingError("Could not check the subscription with Stripe.") from error
        if any(sub.status in ACTIVE_STATUSES for sub in subscriptions.data):
            plan = PRO
    db.set_plan(user_id, plan)
    return plan


def current_plan(row: dict, now: datetime | None = None) -> str:
    """The stored plan, re-checked with Stripe when it is older than ``PLAN_RECHECK``."""
    customer = row.get("stripe_customer_id")
    if not customer or not configured():
        return row.get("plan") or FREE
    checked = parse_datetime(row.get("plan_checked_at"))
    if checked and (now or datetime.now(timezone.utc)) - to_utc(checked) < PLAN_RECHECK:
        return row.get("plan") or FREE
    try:
        return refresh_plan(row["user_id"], customer)
    except BillingError:
        return row.get("plan") or FREE  # keep the last known plan if Stripe is unreachable


def refresh_all_plans() -> int:
    """Re-check every subscriber (used by the daily job). Returns the number of Pro users."""
    pro = 0
    for row in db.billing_users():
        try:
            pro += refresh_plan(row["user_id"], row["stripe_customer_id"]) == PRO
        except BillingError:
            pro += row.get("plan") == PRO
    return pro


def portal_url(user: User, return_url: str) -> str:
    """Stripe's customer portal, where subscribers update cards or cancel."""
    if not user.stripe_customer_id:
        raise BillingError("No subscription is linked to this account.")
    try:
        session = _client().v1.billing_portal.sessions.create(
            params={"customer": user.stripe_customer_id, "return_url": return_url})
    except Exception as error:
        raise BillingError("Could not open the billing portal. Please try again.") from error
    return session.url


def _with_query(url: str, **params: str) -> str:
    parts = urlparse(url)
    query = "&".join(filter(None, [parts.query, urlencode(params, safe="{}")]))
    return urlunparse(parts._replace(query=query))
