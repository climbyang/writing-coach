"""Error scan: the model lists mechanical errors in a draft, one habit and quote each.

Nothing is trusted on its own: a quote must match whole words of the essay, and with
several scans an error counts only if most of them found it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from wcoach.assess import find_quote
from wcoach.habits import HABITS

PROMPT_DIR = Path(__file__).parent / "prompts"
SCAN_PROMPT_VERSION = "scanner-1"
MAX_ERRORS = 80
MAX_QUOTE = 240


class ScanInvalid(ValueError):
    pass


@dataclass(frozen=True)
class Error:
    habit: str
    quote: str
    fix: str
    start: int
    end: int

    def overlaps(self, other: "Error") -> bool:
        return self.start < other.end and other.start < self.end


def scan_system() -> str:
    return (PROMPT_DIR / "scanner.md").read_text(encoding="utf-8")


def scan_request(essay: str) -> str:
    return json.dumps({"mode": "scan", "essay": essay,
                       "habits": [{"id": h.id, "covers": h.covers} for h in HABITS.values()]},
                      ensure_ascii=False)


def locate(text: str, quote: str, taken: set[tuple[int, int]] = frozenset()  # type: ignore
           ) -> tuple[int, int] | None:
    """First whole-word match of quote that is not already taken."""
    for k in range(MAX_ERRORS):
        span = find_quote(text, quote, k)
        if span is None:
            return None
        s, e = span
        split_before = s > 0 and text[s - 1].isalnum() and text[s].isalnum()
        split_after = e < len(text) and text[e].isalnum() and text[e - 1].isalnum()
        if not split_before and not split_after and span not in taken:
            return span
    return None


def validate_scan(raw: dict, essay: str) -> list[Error]:
    items = raw.get("errors") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        raise ScanInvalid("errors missing")
    out: list[Error] = []
    taken: dict[str, set[tuple[int, int]]] = {}
    for it in items[:MAX_ERRORS]:
        if not isinstance(it, dict) or it.get("habit") not in HABITS:
            continue
        quote, fix = it.get("quote"), it.get("fix")
        if not isinstance(quote, str) or not isinstance(fix, str):
            continue
        fix = fix.strip()
        if not fix or len(quote) > MAX_QUOTE or " ".join(fix.split()) == " ".join(quote.split()):
            continue
        used = taken.setdefault(it["habit"], set())
        span = locate(essay, quote, used)
        if span is None:
            continue
        used.add(span)
        out.append(Error(it["habit"], essay[span[0]:span[1]], fix[:MAX_QUOTE], *span))
    return out


def agree(runs: list[list[Error]]) -> list[Error]:
    """Errors reported by more than half of the scans, in reading order."""
    need = len(runs) // 2 + 1
    groups: list[dict[int, Error]] = []
    for i, run in enumerate(runs):
        for err in run:
            for g in groups:
                first = next(iter(g.values()))
                if i not in g and first.habit == err.habit and first.overlaps(err):
                    g[i] = err
                    break
            else:
                groups.append({i: err})
    kept = [min(g.values(), key=lambda e: e.end - e.start) for g in groups if len(g) >= need]
    return sorted(kept, key=lambda e: (e.start, e.end))


def still_there(text: str, errors: list[dict]) -> list[dict]:
    """The errors whose original words still stand in text."""
    taken: dict[str, set[tuple[int, int]]] = {}
    out = []
    for e in errors:
        used = taken.setdefault(e["habit"], set())
        span = locate(text, e["quote"], used)
        if span:
            used.add(span)
            out.append(e)
    return out


def caught(before: list[Error], after: list[Error], text: str) -> int:
    """How many slips the child fixed alone between two versions of a draft: the slip's
    words must be gone from text, and the later scan must have found fewer slips, so that
    rewording around a slip, or a scan that wavers, does not count."""
    gone = len(before) - len(still_there(text, [{"habit": e.habit, "quote": e.quote}
                                                for e in before]))
    return max(0, min(gone, len(before) - len(after)))


def has_speech(text: str) -> bool:
    return sum(text.count(c) for c in '"“”') >= 2
