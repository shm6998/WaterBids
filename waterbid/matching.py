"""Rule-based relevance scoring for environmental opportunities.

Scores come from environmental phrases in the title (weighted most), phrases
in the description, and NAICS codes as a supporting signal. Agency names are
deliberately ignored: an environmental agency also buys office furniture.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

ALL_TOPICS = "All environmental categories"

TOPICS: dict[str, tuple[str, ...]] = {
    "Wastewater": ("wastewater", "waste water", "sewer", "sewage", "biosolids", "sludge", "effluent",
                   "wastewater treatment"),
    "Drinking water": ("drinking water", "water main", "water treatment", "water supply", "water quality",
                       "filtration"),
    "Environmental services": ("environmental", "remediation", "contaminated", "hazardous waste",
                               "spill response", "asbestos", "brownfield"),
    "Laboratory / testing": ("environmental laboratory", "environmental sampling", "water sampling",
                             "soil sampling", "laboratory", "water testing", "analytical testing",
                             "lab services", "pfas", "tsca", "environmental monitoring",
                             "groundwater monitoring", "water quality monitoring", "air quality monitoring",
                             "effluent monitoring"),
    "Infrastructure": ("stormwater", "drainage", "culvert", "pump station", "flood mitigation",
                       "water infrastructure"),
    "Green infrastructure": ("green infrastructure", "bioswale", "bioretention", "permeable pavement",
                             "porous pavement", "green roof", "rain garden", "constructed wetland"),
}

# NAICS codes are supporting evidence only, never proof of scope.
NAICS_BY_TOPIC: dict[str, frozenset[str]] = {
    "Wastewater": frozenset({"221320", "237110"}),
    "Drinking water": frozenset({"221310", "237110"}),
    "Environmental services": frozenset({"541620", "562910", "562211", "562219"}),
    "Laboratory / testing": frozenset({"541380"}),
    "Infrastructure": frozenset({"237110", "237990"}),
    "Green infrastructure": frozenset({"541320", "561730", "237990"}),
}

# These span plenty of non-environmental work, so they earn less credit.
BROAD_NAICS = frozenset({"541380", "237110", "237990", "562219", "541320", "561730"})

CONTEXT_PHRASES = (
    "wastewater", "waste water", "sewage", "sewer", "biosolids", "effluent",
    "drinking water", "water quality", "groundwater", "surface water", "stormwater",
    "water treatment", "water supply", "water main", "pump station",
    "environmental", "remediation", "contaminated", "hazardous waste",
    "spill response", "asbestos", "brownfield", "pfas", "tsca",
    "soil sampling", "water sampling", "air quality", "pollution",
    "flood mitigation", "drainage", "culvert", "sludge", "filtration",
    "green infrastructure", "bioswale", "bioretention", "permeable pavement", "green roof",
)

NEGATIVE_PHRASES = (
    "security alarm", "fire alarm", "intrusion alarm", "access control",
    "cybersecurity", "network monitoring", "server monitoring",
    "it monitoring", "surveillance camera", "ups battery", "battery string",
)

RELEVANCE_LEVELS = ("High", "Medium", "Low")
MINIMUM_RELEVANCE = {"High only": "High", "Medium or higher": "Medium", "All potential matches": "Low"}


@dataclass(frozen=True)
class Match:
    relevance: str
    score: int
    reasons: str


def topic_terms(topic: str) -> tuple[str, ...]:
    if topic == ALL_TOPICS:
        return tuple(sorted({t for terms in TOPICS.values() for t in terms}, key=len, reverse=True))
    if topic not in TOPICS:
        raise ValueError(f"Unknown category: {topic}")
    return TOPICS[topic]


def topic_naics(topic: str) -> frozenset[str]:
    if topic == ALL_TOPICS:
        return frozenset().union(*NAICS_BY_TOPIC.values())
    return NAICS_BY_TOPIC[topic]


ALL_TERMS = topic_terms(ALL_TOPICS)
TOPIC_TERM_SETS = {topic: frozenset(terms) for topic, terms in TOPICS.items()}


@dataclass(frozen=True)
class Analysis:
    """Every phrase found in one opportunity. Independent of the user's filters,
    so it can be computed once per notice and reused for every search."""

    text: str                       # casefolded title + description, for keyword filtering
    title_terms: frozenset[str]
    description_terms: frozenset[str]
    title_context: tuple[str, ...]
    description_context: tuple[str, ...]
    negatives: tuple[str, ...]


def analyze(title: str, description: str) -> Analysis:
    title, description = str(title or ""), str(description or "")
    return Analysis(
        text=f"{title} {description}".casefold(),
        title_terms=frozenset(_find(title, ALL_TERMS)),
        description_terms=frozenset(_find(description, ALL_TERMS)),
        title_context=tuple(_find(title, CONTEXT_PHRASES)),
        description_context=tuple(_find(description, CONTEXT_PHRASES)),
        negatives=tuple(_find(f"{title} {description}", NEGATIVE_PHRASES)),
    )


def score_opportunity(title: str, description: str, naics: str = "", *,
                      topic: str = ALL_TOPICS, keyword: str = "") -> Match | None:
    """Score one opportunity, or return None if it is not a plausible match."""
    return score_analysis(analyze(title, description), naics, topic=topic, keyword=keyword)


def score_analysis(analysis: Analysis, naics: str = "", *, topic: str = ALL_TOPICS,
                   keyword: str = "") -> Match | None:
    extra = keyword.strip().casefold()
    if extra and extra not in analysis.text:
        return None

    if topic == ALL_TOPICS:
        title_hits, description_hits = analysis.title_terms, analysis.description_terms
    elif topic in TOPIC_TERM_SETS:
        terms = TOPIC_TERM_SETS[topic]
        title_hits, description_hits = analysis.title_terms & terms, analysis.description_terms & terms
    else:
        raise ValueError(f"Unknown category: {topic}")
    naics_code = str(naics or "").strip()
    naics_hit = naics_code in topic_naics(topic)
    if not (title_hits or description_hits or naics_hit):
        return None

    title_context, description_context = analysis.title_context, analysis.description_context
    negatives = analysis.negatives

    score = min(len(title_context), 3) * 6 + min(len(description_context), 3) * 3
    if naics_hit:
        score += 1 if naics_code in BROAD_NAICS else 3
    if (title_context or description_context) and title_hits:
        score += 2
    if negatives:
        score -= 10
    if score <= 0:
        return None

    reasons = []
    if title_context:
        reasons.append("Title: " + ", ".join(title_context[:4]))
    if description_context:
        reasons.append("Description: " + ", ".join(description_context[:4]))
    if naics_hit:
        reasons.append(f"NAICS {naics_code}")
    if negatives:
        reasons.append("Penalty for unrelated service: " + ", ".join(negatives[:3]))

    relevance = "High" if score >= 9 else "Medium" if score >= 4 else "Low"
    return Match(relevance, score, "; ".join(reasons))


def meets_minimum(match: Match, minimum: str) -> bool:
    floor = MINIMUM_RELEVANCE[minimum]
    return RELEVANCE_LEVELS.index(match.relevance) <= RELEVANCE_LEVELS.index(floor)


def _find(text: str, phrases: tuple[str, ...]) -> list[str]:
    value = text.casefold()
    # The substring test is a fast pre-filter; the regex then enforces whole words.
    return [phrase for phrase in phrases if phrase in value and _pattern(phrase).search(value)]


@lru_cache(maxsize=512)
def _pattern(phrase: str) -> re.Pattern:
    # Whole-word matching so "lab" does not match "collaboration".
    return re.compile(r"(?<![a-z0-9])" + re.escape(phrase.casefold()) + r"(?![a-z0-9])")
