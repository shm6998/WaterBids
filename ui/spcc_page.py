"""SPCC oil storage applicability screening."""

from __future__ import annotations

import streamlit as st

from ui.common import PRELIMINARY, md, page_header
from waterbid import reports, spcc
from waterbid.validation import US_STATES

EXAMPLE_INVENTORY = [
    {"Container": "Diesel tank", "Location": spcc.ABOVEGROUND, "Capacity (gal)": 500.0, "Quantity": 2,
     "Exclusion": spcc.NO_EXCLUSION},
    {"Container": "Hydraulic oil drums", "Location": spcc.ABOVEGROUND, "Capacity (gal)": 55.0, "Quantity": 4,
     "Exclusion": spcc.NO_EXCLUSION},
    {"Container": "Pad-mounted transformer", "Location": spcc.ABOVEGROUND, "Capacity (gal)": 300.0, "Quantity": 1,
     "Exclusion": spcc.NO_EXCLUSION},
    {"Container": "Lubricant bottles", "Location": spcc.ABOVEGROUND, "Capacity (gal)": 5.0, "Quantity": 20,
     "Exclusion": spcc.UNDER_55},
]

QUESTIONS = {
    "Non-transportation-related operations": "Does the facility have non-transportation-related operations?",
    "Handles oil": "Does the facility store, use, transfer, or otherwise handle oil?",
    "Potential discharge to navigable waters": "Could a discharge reasonably reach navigable waters or adjoining shorelines?",
}

LEVEL_STYLE = {"likely": st.error, "review": st.warning, "not_indicated": st.info, "below": st.success}


def render() -> None:
    page_header("SPCC screening", "Preliminary check of whether the federal Spill Prevention, Control, and "
                                  "Countermeasure rule (40 CFR Part 112) applies to a facility.")
    st.info(PRELIMINARY)

    c1, c2 = st.columns(2)
    facility = c1.text_input("Facility name", max_chars=120)
    states = sorted(US_STATES)
    state = c2.selectbox("State", states, index=states.index("NY"))

    st.subheader("1. Facility conditions")
    answers = {label: st.segmented_control(question, spcc.ANSWERS, default="Unsure", key=f"spcc_{label}")
               or "Unsure" for label, question in QUESTIONS.items()}
    st.caption("Discharge potential needs a site-specific review of drainage and pathways. "
               "Distance or secondary containment alone does not decide it.")

    st.subheader("2. Oil container inventory")
    st.caption("Enter shell capacity, not current contents. Include oil-filled operational equipment such as "
               "transformers. Claim an exclusion only once it is verified.")
    rows = st.data_editor(
        EXAMPLE_INVENTORY, num_rows="dynamic", key="spcc_inventory",
        column_config={
            "Container": st.column_config.TextColumn(required=True, max_chars=80),
            "Location": st.column_config.SelectboxColumn(options=spcc.LOCATIONS, required=True, width="medium"),
            "Capacity (gal)": st.column_config.NumberColumn(min_value=0.01, max_value=10_000_000, step=1.0,
                                                            required=True, format="%.0f"),
            "Quantity": st.column_config.NumberColumn(min_value=1, max_value=10_000, step=1, required=True),
            "Exclusion": st.column_config.SelectboxColumn(options=spcc.EXCLUSIONS, required=True, width="medium"),
        },
    )
    inventory = spcc.evaluate_inventory(rows)
    if inventory.ledger:
        st.dataframe(inventory.ledger, hide_index=True,
                     column_config={"Total capacity (gal)": st.column_config.NumberColumn(format="%.0f"),
                                    "Counted (gal)": st.column_config.NumberColumn(format="%.0f")})
    c1, c2 = st.columns(2)
    c1.metric("Counted aboveground capacity", f"{inventory.aboveground:,.0f} gal",
              help=f"Threshold: more than {spcc.ABOVEGROUND_THRESHOLD:,} gallons.")
    c2.metric("Counted completely buried capacity", f"{inventory.buried:,.0f} gal",
              help=f"Threshold: more than {spcc.BURIED_THRESHOLD:,} gallons.")

    st.subheader("3. Applicability")
    finding = spcc.applicability(inventory, *answers.values())
    LEVEL_STYLE[finding.level](f"**{finding.headline}.** {finding.detail}")
    for flag in inventory.flags:
        st.markdown(f"- {md(flag)}")

    st.subheader("4. Qualified facility pathway")
    qualified = history = None
    if finding.level == "likely":
        history = st.segmented_control(
            "In the last three years, did the facility have a single discharge of more than 1,000 gallons, "
            "or two discharges of more than 42 gallons each within any 12-month period, to navigable waters?",
            spcc.ANSWERS, default="Unsure", key="spcc_history") or "Unsure"
        qualified = spcc.qualified_facility(inventory, history)
        LEVEL_STYLE[qualified.level](f"**{qualified.headline}.** {qualified.detail}")
        st.caption("Discharge volumes count oil that reached navigable waters or adjoining shorelines, "
                   "not oil spilled on site.")
    else:
        st.caption("Assessed after a positive applicability result.")

    st.subheader("5. Report")
    st.download_button(
        "Download screening report (PDF)",
        reports.spcc_report(facility=facility.strip(), state=state, answers=answers, inventory=inventory,
                            finding=finding, qualified=qualified, spill_history=history),
        file_name="waterbid_spcc_screening.pdf", mime="application/pdf", type="primary",
    )
    st.markdown("References: [EPA SPCC applicability]"
                "(https://www.epa.gov/oil-spills-prevention-and-preparedness-regulations/"
                "does-spill-prevention-control-and-countermeasure) · "
                "[Qualified facilities](https://www.epa.gov/oil-spills-prevention-and-preparedness-regulations/"
                "my-facility-qualified-facility-under-spcc-rule) · "
                "[40 CFR Part 112](https://www.ecfr.gov/current/title-40/chapter-I/subchapter-D/part-112)")
