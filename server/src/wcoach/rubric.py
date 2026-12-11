"""Writing criteria and score arithmetic.

Narrative and persuasive follow the ten NAPLAN writing criteria with their published
maximums; information writing is not a NAPLAN genre, so it reuses the same frame with an
"explanation and detail" criterion in place of character/setting. The model only proposes
a level per criterion; totals are always computed here.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Genre = Literal["narrative", "persuasive", "information"]
GENRES: tuple[Genre, ...] = ("narrative", "persuasive", "information")
RUBRIC_VERSION = "naplan-2026.1"

# Below this share of assessable marks, an overall total would mislead, so none is shown.
MIN_ASSESSED_SHARE = 0.7


@dataclass(frozen=True)
class Criterion:
    id: str
    label: str
    max: int


def _common(genre_specific: Criterion, paragraphing_max: int) -> tuple[Criterion, ...]:
    return (
        Criterion("audience", "Audience", 6),
        Criterion("text_structure", "Text structure", 4),
        Criterion("ideas", "Ideas", 5),
        genre_specific,
        Criterion("vocabulary", "Vocabulary", 5),
        Criterion("cohesion", "Cohesion", 4),
        Criterion("paragraphing", "Paragraphing", paragraphing_max),
        Criterion("sentence_structure", "Sentence structure", 6),
        Criterion("punctuation", "Punctuation", 5),
        Criterion("spelling", "Spelling", 6),
    )


CRITERIA: dict[Genre, tuple[Criterion, ...]] = {
    "narrative": _common(Criterion("character_setting", "Character and setting", 4), 2),
    "persuasive": _common(Criterion("persuasive_devices", "Persuasive devices", 4), 3),
    "information": _common(Criterion("explanation_detail", "Explanation and detail", 4), 3),
}


@dataclass(frozen=True)
class Total:
    score: int
    max_assessed: int
    max_full: int


def max_full(genre: Genre) -> int:
    return sum(c.max for c in CRITERIA[genre])


def total(genre: Genre, levels: dict[str, int | None]) -> Total | None:
    """Sum assessed levels. None means "not assessable" and leaves both sides of the
    fraction; if too little could be assessed, return None rather than a misleading total."""
    score = 0
    assessed = 0
    for c in CRITERIA[genre]:
        level = levels.get(c.id)
        if level is None:
            continue
        if not 0 <= level <= c.max:
            raise ValueError(f"{c.id} level {level} outside 0..{c.max}")
        score += level
        assessed += c.max
    full = max_full(genre)
    if assessed < full * MIN_ASSESSED_SHARE:
        return None
    return Total(score, assessed, full)
