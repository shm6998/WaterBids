"""Sign-in, subscription, and saved-search settings."""

from __future__ import annotations

import streamlit as st

from ui.common import flash, md, page_header, show_flashes
from ui.session import accounts_enabled, current_user, refresh_user, sign_in_button
from waterbid import accounts, billing, db
from waterbid.notifications import email_configured


def _return_url() -> str:
    url = str(getattr(st.context, "url", "") or "")
    return url.split("?")[0] or "http://localhost:8501/account"


def _handle_checkout_return(user: accounts.User) -> None:
    result = st.query_params.get("checkout")
    if not result:
        return
    del st.query_params["checkout"]
    if result == "cancelled":
        flash("info", "Checkout cancelled. You have not been charged.")
        return
    try:
        if billing.complete_checkout(user, result):
            flash("success", "Welcome to WaterBid Pro! Your alerts and saved-search emails are now active.")
        else:
            flash("warning", "We could not confirm that payment. If you were charged, contact support.")
    except billing.BillingError as error:
        flash("error", str(error))
    refresh_user()
    st.rerun()


def render() -> None:
    page_header("Account", "Your plan, billing, and saved-search emails.")
    show_flashes()

    if not accounts_enabled():
        st.info("This copy of WaterBid runs in single-user mode on your computer, with every feature included. "
                "Accounts and subscriptions are used on the hosted website.")
        _saved_searches(accounts.LOCAL)
        return

    user = current_user()
    if user is None:
        _signed_out()
        return
    _handle_checkout_return(user)

    with st.container(border=True):
        c1, c2 = st.columns([3, 1])
        c1.markdown(f"**{md(user.display_name)}**")
        c1.caption(md(user.email or "No email address on this account"))
        c2.badge("Pro" if user.is_pro else "Free", color="green" if user.is_pro else "gray")
        if user.email and not user.email_verified:
            st.warning("Verify your email address (check your inbox for a message from the sign-in service) "
                       "to receive alerts.")
        if st.button("Sign out", icon=":material/logout:"):
            refresh_user()
            st.logout()

    _plan(user)
    _saved_searches(user)


def _signed_out() -> None:
    st.markdown("Create a free account to keep a personal watchlist and track your bids. Sign in with Google, "
                "Microsoft, or your email address.")
    sign_in_button("Sign in or create an account", key="account_sign_in")
    _plan_comparison()


def _plan_comparison() -> None:
    free, pro = st.columns(2)
    with free.container(border=True, height="stretch"):
        st.markdown("**Free**")
        st.markdown("- Search contracts and grants\n- Personal watchlist and bid tracking\n- Calendar export\n"
                    "- Facility lookup, award history, SPCC, and DMR tools")
    with pro.container(border=True, height="stretch"):
        st.markdown(f"**Pro: {accounts.PRO_PRICE}**")
        st.markdown("- Everything in Free\n" + "\n".join(f"- {item}" for item in accounts.PRO_FEATURES))


def _plan(user: accounts.User) -> None:
    st.subheader("Plan")
    if user.is_admin and not user.stripe_customer_id:
        st.success("Administrator account: every Pro feature is included.")
        return
    if user.is_pro:
        st.success("You're on WaterBid Pro. Thank you!")
        if user.stripe_customer_id and billing.configured():
            try:
                st.link_button("Manage billing or cancel", billing.portal_url(user, _return_url()),
                               icon=":material/credit_card:")
            except billing.BillingError as error:
                st.warning(str(error))
        return

    _plan_comparison()
    if not billing.configured():
        st.caption("Subscriptions are not available yet.")
        return
    if not user.email_verified:
        st.caption("Verify your email address before subscribing.")
        return
    if st.button(f"Upgrade to Pro for {accounts.PRO_PRICE}", type="primary", icon=":material/upgrade:"):
        try:
            url = billing.checkout_url(user, _return_url())
        except billing.BillingError as error:
            st.error(str(error))
        else:
            st.link_button("Continue to secure checkout", url, type="primary", icon=":material/lock:")
            st.caption("Payments are processed by Stripe. Cancel any time from this page.")


def _saved_searches(user: accounts.User) -> None:
    st.subheader("Saved searches")
    searches = db.list_saved_searches(user.user_id)
    if not searches:
        st.caption("Save a search from the Opportunities page to get a daily email of new matches"
                   + ("." if user.is_pro else " (Pro)."))
        return
    if not email_configured() and not accounts_enabled():
        st.caption("Daily emails are sent by the hosted website's scheduled job.")
    for search in searches:
        criteria = search["criteria"]
        with st.container(border=True):
            c1, c2, c3 = st.columns([4, 2, 1])
            c1.markdown(f"**{md(search['name'])}**")
            c1.caption(md(f"{criteria.get('topic')} · {criteria.get('minimum_relevance')}"
                          + (f" · keyword: {criteria['keyword']}" if criteria.get("keyword") else "")))
            enabled = c2.toggle("Daily email", value=bool(search["email_alerts"]), key=f"alerts_{search['id']}",
                                disabled=not user.is_pro)
            if enabled != bool(search["email_alerts"]):
                db.set_saved_search_alerts(user.user_id, search["id"], enabled)
                st.rerun()
            if c3.button("Delete", key=f"delete_search_{search['id']}", icon=":material/delete:"):
                db.delete_saved_search(user.user_id, search["id"])
                flash("info", f"Deleted saved search: {md(search['name'])}")
                st.rerun()
