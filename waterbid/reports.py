"""PDF reports for SPCC screening and DMR calculations."""

from __future__ import annotations

from datetime import date
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from waterbid import __version__
from waterbid.spcc import ABOVEGROUND_THRESHOLD, BURIED_THRESHOLD, Finding, Inventory

INK = colors.HexColor("#163a53")
RULE = colors.HexColor("#c7d4db")
HEADER_FILL = colors.HexColor("#e7eff4")


def _styles():
    styles = getSampleStyleSheet()
    styles["Title"].textColor = INK
    styles["Heading2"].textColor = INK
    styles["Normal"].leading = 14
    styles.add(ParagraphStyle("Banner", parent=styles["Normal"], textColor=colors.HexColor("#8a4b08"),
                              fontName="Helvetica-Bold"))
    styles.add(ParagraphStyle("Small", parent=styles["Normal"], fontSize=8, leading=10, textColor=colors.grey))
    return styles


def _p(text: object, style) -> Paragraph:
    return Paragraph(escape(str(text if text not in (None, "") else "Not provided")), style)


def _field(label: str, value: object, style) -> Paragraph:
    shown = value if value not in (None, "") else "Not provided"
    return Paragraph(f"<b>{escape(label)}:</b> {escape(str(shown))}", style)


def _table(rows: list[list], widths: list[int], style) -> Table:
    data = [[Paragraph(f"<b>{escape(str(cell))}</b>", style) for cell in rows[0]]]
    data += [[Paragraph(escape(str(c)), style) for c in row] for row in rows[1:]]
    table = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), HEADER_FILL),
        ("GRID", (0, 0), (-1, -1), 0.3, RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def _build(elements: list) -> bytes:
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, leftMargin=45, rightMargin=45, topMargin=45, bottomMargin=45,
                            title="WaterBid report", author=f"WaterBid {__version__}")
    doc.build(elements)
    return buffer.getvalue()


def _fmt(value: float | None, unit: str = "", places: int = 3) -> str:
    return "Not calculated" if value is None else f"{value:,.{places}f} {unit}".strip()


# ------------------------------------------------------------------ SPCC

def spcc_report(*, facility: str, state: str, answers: dict[str, str], inventory: Inventory,
                finding: Finding, qualified: Finding | None, spill_history: str | None) -> bytes:
    s = _styles()
    elements = [
        Paragraph("SPCC Applicability Screening", s["Title"]),
        Paragraph("Preliminary screening only. Not an SPCC plan or a regulatory determination.", s["Banner"]),
        Spacer(1, 12),
        _field("Facility", facility, s["Normal"]),
        _field("State", state, s["Normal"]),
        _field("Screening date", date.today().isoformat(), s["Normal"]),
        Spacer(1, 10), Paragraph("Facility conditions", s["Heading2"]),
    ]
    elements += [_field(question, answer, s["Normal"]) for question, answer in answers.items()]

    elements += [Spacer(1, 10), Paragraph("Oil storage inventory", s["Heading2"])]
    rows = [["Container", "Location", "Total (gal)", "Counted (gal)", "Treatment"]]
    rows += [[r["Container"], r["Location"], f"{r['Total capacity (gal)']:,.0f}", f"{r['Counted (gal)']:,.0f}",
              r["Treatment"]] for r in inventory.ledger]
    elements.append(_table(rows, [100, 115, 65, 70, 165], s["Normal"]))

    elements += [
        Spacer(1, 10), Paragraph("Counted capacity", s["Heading2"]),
        Paragraph(f"Aboveground: <b>{inventory.aboveground:,.0f} gal</b> "
                  f"(threshold: more than {ABOVEGROUND_THRESHOLD:,} gal)", s["Normal"]),
        Paragraph(f"Completely buried: <b>{inventory.buried:,.0f} gal</b> "
                  f"(threshold: more than {BURIED_THRESHOLD:,} gal)", s["Normal"]),
        Spacer(1, 10), Paragraph("Preliminary result", s["Heading2"]),
        Paragraph(f"<b>{escape(finding.headline)}</b>. {escape(finding.detail)}", s["Normal"]),
    ]
    if inventory.flags:
        elements.append(Paragraph("Unresolved items", s["Heading2"]))
        elements += [_p("• " + flag, s["Normal"]) for flag in inventory.flags]
    if qualified is not None:
        elements += [
            Spacer(1, 10), Paragraph("Qualified facility pathway", s["Heading2"]),
            _field("Discharge history response", spill_history, s["Normal"]),
            Paragraph(f"<b>{escape(qualified.headline)}</b>. {escape(qualified.detail)}", s["Normal"]),
        ]
    elements += [
        Spacer(1, 12), Paragraph("References", s["Heading2"]),
        Paragraph("40 CFR 112.1 (applicability and exclusions); 40 CFR 112.3(g) and 112.6 (qualified facilities). "
                  "https://www.ecfr.gov/current/title-40/chapter-I/subchapter-D/part-112", s["Normal"]),
        Spacer(1, 8), Paragraph("Limitations", s["Heading2"]),
        Paragraph("This report records user-entered information and automated preliminary calculations. It does not "
                  "verify storage classifications, exclusions, discharge history, discharge pathways, facility "
                  "boundaries, or state requirements. Obtain qualified professional review before making "
                  "compliance decisions.", s["Normal"]),
    ]
    return _build(elements)


# ------------------------------------------------------------------- DMR

def dmr_report(*, facility: dict, parameter: str, unit: str, flow_unit: str, samples: list,
               statistics: dict, daily: dict, method: str, method_result: float | None,
               method_error: str | None, comparisons: list[dict]) -> bytes:
    s = _styles()
    elements = [
        Paragraph("Discharge Monitoring Summary", s["Title"]),
        Paragraph("Preliminary draft. Not for regulatory submission.", s["Banner"]),
        Spacer(1, 8),
        Paragraph("Calculations must be verified against the applicable discharge permit before any regulatory use.",
                  s["Normal"]),
        Spacer(1, 8), Paragraph("Facility and permit", s["Heading2"]),
    ]
    elements += [_field(label, value, s["Normal"]) for label, value in facility.items()]

    elements += [
        Spacer(1, 8), Paragraph("Summary statistics", s["Heading2"]),
        _field("Parameter", parameter, s["Normal"]),
        _field("Samples", statistics["count"], s["Normal"]),
        _field("Average", _fmt(statistics["average"], unit), s["Normal"]),
        _field("Maximum", _fmt(statistics["maximum"], unit), s["Normal"]),
        _field("Minimum", _fmt(statistics["minimum"], unit), s["Normal"]),
        Spacer(1, 8), Paragraph("Selected averaging method", s["Heading2"]),
        _field("Method", method, s["Normal"]),
        _field("Result", _fmt(method_result, unit) if method_error is None else f"Not calculated: {method_error}",
               s["Normal"]),
    ]

    if comparisons:
        rows = [["Comparison", "Value", "Entered limit", "Outcome"]]
        rows += [[c["Comparison"], _fmt(c["Value"], unit), _fmt(c["Limit"], unit), c["Outcome"]] for c in comparisons]
        elements += [Spacer(1, 8), KeepTogether([Paragraph("Comparison with entered limits", s["Heading2"]),
                                                 _table(rows, [150, 100, 100, 135], s["Normal"])])]

    rows = [["Date", f"Result ({unit})", f"Flow ({flow_unit})", "Hours", "Qualifier", "DL", "RL"]]
    rows += [[sm.sample_date.isoformat(), f"{sm.result:.3f}", _opt(sm.flow), _opt(sm.duration_hours, 2),
              sm.qualifier, _opt(sm.detection_limit), _opt(sm.reporting_limit)] for sm in samples]
    elements += [Spacer(1, 8), KeepTogether([Paragraph("Individual results", s["Heading2"]),
                                             _table(rows, [70, 70, 70, 45, 90, 70, 70], s["Normal"])])]

    rows = [["Date", "Samples", "Average", "Maximum", "Minimum"]]
    rows += [[day, v["count"], f"{v['average']:.3f}", f"{v['maximum']:.3f}", f"{v['minimum']:.3f}"]
             for day, v in daily.items()]
    elements += [Spacer(1, 8), KeepTogether([Paragraph(f"Daily statistics ({unit})", s["Heading2"]),
                                             _table(rows, [100, 70, 100, 100, 100], s["Normal"])])]

    elements += [Spacer(1, 12), Paragraph(f"Generated by WaterBid {__version__} on {date.today().isoformat()}.",
                                          s["Small"])]
    return _build(elements)


def _opt(value: float | None, places: int = 3) -> str:
    return "" if value is None else f"{value:.{places}f}"
