"""WaterBid Streamlit entry point: ``streamlit run app.py``."""

import logging

import streamlit as st

from ui import account, awards, dmr_page, facilities, navigation, opportunities, overview, spcc_page, watchlist
from ui.common import md
from ui.session import accounts_enabled, current_user, sign_in_button
from waterbid import db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

st.set_page_config(page_title="WaterBid", page_icon="💧", layout="wide")

navigation.PAGES.update(
    overview=st.Page(overview.render, title="Overview", icon=":material/water_drop:", url_path="overview",
                     default=True),
    opportunities=st.Page(opportunities.render, title="Opportunities", icon=":material/search:",
                          url_path="opportunities"),
    watchlist=st.Page(watchlist.render, title="Watchlist", icon=":material/bookmark:", url_path="watchlist"),
    awards=st.Page(awards.render, title="Award history", icon=":material/payments:", url_path="awards"),
    facilities=st.Page(facilities.render, title="Facility lookup", icon=":material/factory:",
                       url_path="facilities"),
    spcc=st.Page(spcc_page.render, title="SPCC screening", icon=":material/oil_barrel:", url_path="spcc"),
    dmr=st.Page(dmr_page.render, title="DMR assistant", icon=":material/calculate:", url_path="dmr"),
    account=st.Page(account.render, title="Account", icon=":material/account_circle:", url_path="account"),
)

pages = navigation.PAGES
page = st.navigation({
    "": [pages["overview"]],
    "Business development": [pages["opportunities"], pages["watchlist"], pages["awards"]],
    "Compliance": [pages["facilities"], pages["spcc"], pages["dmr"]],
    "Settings": [pages["account"]],
})


def _sidebar_account() -> None:
    with st.sidebar:
        user = current_user()
        if user is None:
            sign_in_button(key="sidebar_sign_in")
        else:
            st.caption(md(f"Signed in as {user.email or user.display_name}"))
            st.badge("Pro" if user.is_pro else "Free plan", color="green" if user.is_pro else "gray")


try:
    if accounts_enabled():
        _sidebar_account()
    page.run()
except Exception as error:
    if not db.is_unavailable(error):
        raise
    logging.getLogger("waterbid").exception("Database unavailable")
    st.error("WaterBid can't reach its database right now. Please try again in a minute.")
