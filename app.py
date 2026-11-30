"""WaterBid Streamlit entry point: ``streamlit run app.py``."""

import logging

import streamlit as st

from ui import awards, dmr_page, facilities, navigation, opportunities, overview, spcc_page, watchlist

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
)

pages = navigation.PAGES
st.navigation({
    "": [pages["overview"]],
    "Business development": [pages["opportunities"], pages["watchlist"], pages["awards"]],
    "Compliance": [pages["facilities"], pages["spcc"], pages["dmr"]],
}).run()
