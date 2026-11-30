"""Page registry, filled in by ``app.py`` so pages can link to each other."""

from __future__ import annotations

import streamlit as st

PAGES: dict[str, st.Page] = {}


def go_to(name: str) -> None:
    st.switch_page(PAGES[name])
