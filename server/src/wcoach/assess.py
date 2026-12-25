"""Assessment request building and strict validation of the model's reply.

The model proposes a level and evidence per criterion; this module checks every quote
against the essay, drops what it cannot find, and computes the total itself. A reply with
structural faults (missing or duplicate criteria, out-of-range levels, no usable priority)
raises AssessInvalid so the caller can retry once.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from statistics import median_low

from wcoach.moves import MOVES
from wcoach.rubric import CRITERIA, RUBRIC_VERSION, Genre, Total, total

PROMPT_DIR = Path(__file__).parent / "prompts"
ASSESSOR_PROMPT_VERSION = "assessor-4"
MAX_PRIORITIES = 3
KINDS = ("mechanical", "thinking")


class AssessInvalid(ValueError):
    pass


@dataclass
class Evidence:
    quote: str
    start: int
    end: int


@dataclass
class CriterionResult:
    id: str
    label: str
    max: int
    level: int | None
    reason: str
    evidence: list[Evidence] = field(default_factory=list)


@dataclass
class Note:
    quote: str
    start: int
    end: int
    comment: str


@dataclass
class Priority:
    skill: str
    kind: str
    quote: str
    start: int
    end: int
    why: str
    goal: str


@dataclass
class MoveResult:
    id: str
    shown: bool
    quote: str = ""
    start: int = 0
    end: int = 0


@dataclass
class Assessment:
    genre: str
    criteria: list[CriterionResult]
    strengths: list[Note]
    priorities: list[Priority]
    fact_flags: list[Note]
    summary: str
    parent_summary: str
    invalid: list[str]
    total: Total | None
    rubric_version: str = RUBRIC_VERSION
    prompt_version: str = ASSESSOR_PROMPT_VERSION
    samples: list[int] = field(default_factory=list)  # each marker's own total
    moves: list[MoveResult] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    def levels(self) -> dict[str, int | None]:
        return {c.id: c.level for c in self.criteria}


# ---- quote matching ---------------------------------------------------------------------

_CHAR_MAP = str.maketrans({"‘": "'", "’": "'", "‚": "'", "′": "'",
                           "“": '"', "”": '"', "„": '"', "″": '"',
                           "–": "-", "—": "-", " ": " "})


def _list(v: object) -> list:
    """A model field that should be a list; anything else counts as empty."""
    return v if isinstance(v, list) else []


def _normalize(text: str) -> tuple[str, list[int]]:
    """Fold curly quotes/dashes and collapse whitespace runs; return the folded text and,
    for each folded character, its index in the original."""
    out: list[str] = []
    index: list[int] = []
    prev_space = False
    for i, ch in enumerate(text):
        ch = ch.translate(_CHAR_MAP)
        if ch.isspace():
            if prev_space:
                continue
            ch = " "
            prev_space = True
        else:
            prev_space = False
        out.append(ch)
        index.append(i)
    return "".join(out), index


def find_quote(essay: str, quote: str, occurrence: int = 0) -> tuple[int, int] | None:
    """Locate quote in essay allowing only quote-mark, dash and whitespace differences.
    Returns (start, end) offsets into the original essay, or None."""
    q, _ = _normalize(quote.strip())
    q = q.strip().strip('"').strip()
    if not q:
        return None
    hay, index = _normalize(essay)
    pos = -1
    for _ in range(occurrence + 1):
        pos = hay.find(q, pos + 1)
        if pos < 0:
            return None
    return index[pos], index[pos + len(q) - 1] + 1


# ---- request ----------------------------------------------------------------------------

def assessor_system() -> str:
    return (PROMPT_DIR / "assessor.md").read_text(encoding="utf-8")


def build_request(genre: Genre, year_target: int, title: str, prompt: str,
                  essay_text: str, focus_move: str = "",
                  earlier: dict | None = None) -> tuple[str, str]:
    """earlier is what recent feedback already said, so this feedback can say something new."""
    payload = {
        "genre": genre,
        "target_year": year_target,
        "task_title": title,
        "task_prompt": prompt,
        "criteria": [{"id": c.id, "label": c.label, "max": c.max} for c in CRITERIA[genre]],
        "moves": [{"id": m.id, "looks_like": m.looks_like} for m in MOVES[genre]],
        "focus_move": focus_move,
        "earlier": earlier or {"praised": [], "worked_on": []},
        "essay": essay_text,
    }
    return assessor_system(), json.dumps(payload, ensure_ascii=False)


# ---- validation -------------------------------------------------------------------------

def _str(v: object, limit: int = 600) -> str:
    return (v if isinstance(v, str) else "").strip()[:limit]


def _note(item: object, essay: str, comment_key: str, invalid: list[str],
          where: str) -> Note | None:
    if not isinstance(item, dict):
        return None
    quote = _str(item.get("quote"))
    span = find_quote(essay, quote)
    if span is None:
        invalid.append(f"{where}: quote not found")
        return None
    return Note(essay[span[0]:span[1]], span[0], span[1], _str(item.get(comment_key)))


def validate(raw: dict, genre: Genre, essay: str) -> Assessment:
    if not isinstance(raw, dict):
        raise AssessInvalid("reply is not an object")
    invalid: list[str] = []
    spec = {c.id: c for c in CRITERIA[genre]}

    items = raw.get("criteria")
    if not isinstance(items, list):
        raise AssessInvalid("criteria missing")
    seen: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict) or item.get("id") not in spec:
            raise AssessInvalid(f"unknown criterion {item!r:.60}")
        if item["id"] in seen:
            raise AssessInvalid(f"duplicate criterion {item['id']}")
        seen[item["id"]] = item
    missing = set(spec) - set(seen)
    if missing:
        raise AssessInvalid(f"missing criteria {sorted(missing)}")

    results: list[CriterionResult] = []
    for cid, c in spec.items():
        item = seen[cid]
        level = item.get("level")
        if level == -1:  # "cannot be judged"; a strict schema has no null
            level = None
        if level is not None:
            if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= c.max:
                raise AssessInvalid(f"{cid} level {level!r} outside 0..{c.max}")
        evidence: list[Evidence] = []
        quotes = item.get("evidence") or []
        if not isinstance(quotes, list):
            quotes = []
        lost = False
        for q in quotes[:3]:
            span = find_quote(essay, _str(q.get("quote") if isinstance(q, dict) else q))
            if span is None:
                lost = True
                continue
            evidence.append(Evidence(essay[span[0]:span[1]], span[0], span[1]))
        if level is not None and (lost or not evidence):
            # A rating whose evidence is invented or absent is not shown as a rating.
            invalid.append(f"{cid}: evidence {'not found' if lost else 'missing'}")
            level = None
        results.append(CriterionResult(cid, c.label, c.max, level, _str(item.get("reason")),
                                       evidence))

    strengths = [n for n in (_note(s, essay, "comment", invalid, "strength")
                             for s in _list(raw.get("strengths"))[:2]) if n]

    priorities: list[Priority] = []
    for p in _list(raw.get("priorities"))[:MAX_PRIORITIES]:
        if not isinstance(p, dict):
            continue
        span = find_quote(essay, _str(p.get("quote")))
        if span is None:
            invalid.append("priority: quote not found")
            continue
        kind = p.get("kind") if p.get("kind") in KINDS else "thinking"
        priorities.append(Priority(_str(p.get("skill"), 60) or "general", kind,
                                   essay[span[0]:span[1]], span[0], span[1],
                                   _str(p.get("why")), _str(p.get("goal"))))
    if not priorities:
        raise AssessInvalid("no usable priority")

    facts = [n for n in (_note(f, essay, "note", invalid, "fact")
                         for f in _list(raw.get("fact_flags"))[:2]) if n]

    moves: list[MoveResult] = []
    claimed = {m.get("id"): m for m in _list(raw.get("moves")) if isinstance(m, dict)}
    for m in MOVES[genre]:
        item = claimed.get(m.id) or {}
        # A move counts only with the sentence that shows it.
        span = find_quote(essay, _str(item.get("quote"))) if item.get("shown") is True else None
        moves.append(MoveResult(m.id, True, essay[span[0]:span[1]], *span) if span
                     else MoveResult(m.id, False))

    levels = {r.id: r.level for r in results}
    return Assessment(
        genre=genre, criteria=results, strengths=strengths, priorities=priorities,
        fact_flags=facts, summary=_str(raw.get("summary")),
        parent_summary=_str(raw.get("parent_summary"), 1200), invalid=invalid,
        total=total(genre, levels), moves=moves,
    )


# ---- several markers --------------------------------------------------------------------

def consensus(runs: list[Assessment]) -> Assessment:
    """Combine independent assessments of one text into a steadier one.

    Each criterion takes its median level, with the reason and evidence of a run that gave
    that level. Comments and priorities come whole from the run with the middle total, so
    the child never reads a patchwork of different opinions."""
    def share(a: Assessment) -> float:
        return a.total.score / a.total.max_assessed if a.total else 0.0

    scored = sorted((r for r in runs if r.total), key=share)
    base = scored[(len(scored) - 1) // 2] if scored else runs[0]
    criteria: list[CriterionResult] = []
    for i, own in enumerate(base.criteria):
        rated = [r.criteria[i] for r in runs if r.criteria[i].level is not None]
        if rated:
            level = median_low([c.level for c in rated])
            if own.level != level:
                own = next(c for c in rated if c.level == level)
        criteria.append(own)
    moves: list[MoveResult] = []
    for i, own in enumerate(base.moves):
        showing = [r.moves[i] for r in runs if r.moves[i].shown]
        moves.append((own if own.shown else showing[0]) if 2 * len(showing) > len(runs)
                     else MoveResult(own.id, False))
    return replace(base, criteria=criteria, moves=moves,
                   total=total(base.genre, {c.id: c.level for c in criteria}),
                   samples=[r.total.score for r in scored])
