"""Coaching exercise rules (pure) and coach-model request/reply handling.

Two kinds of exercise, following how the child was tutored before:
- mechanical (capitals, punctuation, spelling, agreement, homophones): the rule is shown on
  an unrelated sentence (see plan.py), then the child finds the slips in their own writing;
- thinking (ideas, detail, reasons, structure, word choice): only a sentence starter and a
  question at first; each "more help" reveals one deeper hint, the last being a similar
  example — never the answer to this sentence.

The child edits their own passage in place, so an attempt is always the whole passage.

The server, not the model, decides status and hint level. Seeing the example never marks
an exercise done; only a "correct" verdict on the child's own attempt does.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"
COACH_PROMPT_VERSION = "coach-4"
MAX_HINT = 3
SKIP_AFTER = 4          # failed attempts before skipping is offered
HINT_AFTER = 2          # misses in a row at one hint level before the next hint comes by itself
THINKING_ENOUGH = 3     # real improvements to a thinking exercise that finish it
MAX_ATTEMPT_CHARS = 4000
MIN_KEPT = 0.6           # an attempt shorter than this share of the passage lost text
VERDICTS = ("correct", "partly_correct", "try_again")


class CoachInvalid(ValueError):
    pass


@dataclass(frozen=True)
class ExerciseState:
    kind: str           # mechanical | thinking
    status: str         # active | offer_skip | done | skipped
    hint_level: int
    attempts: int


def on_attempt(s: ExerciseState, verdict: str, missed: int = 0) -> ExerciseState:
    """missed counts the try_again verdicts just before this one at the same hint level."""
    if s.status in ("done", "skipped"):
        raise ValueError("exercise is finished")
    attempts = s.attempts + 1
    if verdict == "correct":
        return replace(s, attempts=attempts, status="done")
    if s.kind == "thinking" and verdict == "partly_correct" and attempts >= THINKING_ENOUGH:
        return replace(s, attempts=attempts, status="done")
    status = "offer_skip" if attempts >= SKIP_AFTER else "active"
    hint = s.hint_level + (verdict == "try_again" and missed + 1 >= HINT_AFTER)
    return replace(s, attempts=attempts, status=status, hint_level=min(MAX_HINT, hint))


def on_hint(s: ExerciseState) -> ExerciseState:
    if s.status in ("done", "skipped"):
        raise ValueError("exercise is finished")
    return replace(s, hint_level=min(MAX_HINT, s.hint_level + 1))


def on_skip(s: ExerciseState) -> ExerciseState:
    if s.status in ("done", "skipped"):
        raise ValueError("exercise is finished")
    if s.status != "offer_skip":
        raise ValueError("skip is offered only after several tries")
    return replace(s, status="skipped")


def same_words(a: str, b: str) -> bool:
    return a.split() == b.split()


def lost_text(passage: str, attempt: str) -> bool:
    return len(attempt.split()) < MIN_KEPT * len(passage.split())


def visible(opening: dict, kind: str, hint_level: int) -> dict:
    """What the child sees for an exercise at a given hint level."""
    hints = opening.get("hints") or []
    out = {"intro": opening.get("intro", ""), "task": opening.get("task", ""),
           "starter": opening.get("starter", ""), "example": "", "hints": []}
    if kind == "mechanical":
        out["example"] = opening.get("example", "")
        out["hints"] = hints[:hint_level]
    else:
        out["hints"] = hints[:min(hint_level, MAX_HINT - 1)]
        if hint_level >= MAX_HINT:
            out["example"] = hints[MAX_HINT - 1] if len(hints) >= MAX_HINT else ""
    return out


# ---- model I/O --------------------------------------------------------------------------

def coach_system() -> str:
    return (PROMPT_DIR / "coach.md").read_text(encoding="utf-8")


def open_request(genre: str, year_target: int, essay: str, passage: str,
                 exercise: dict) -> str:
    return json.dumps({"mode": "open", "genre": genre, "target_year": year_target,
                       "essay": essay, "passage": passage, "exercise": exercise},
                      ensure_ascii=False)


def check_request(genre: str, year_target: int, exercise: dict, shown: dict, passage: str,
                  targets: list[dict], hint_level: int, attempt: str,
                  previous: list[dict]) -> str:
    return json.dumps({"mode": "check", "genre": genre, "target_year": year_target,
                       "exercise": exercise, "shown": shown, "passage": passage,
                       "slips": targets, "hint_level": hint_level,
                       "previous_feedback": previous[-2:], "attempt": attempt},
                      ensure_ascii=False)


def _s(v: object, limit: int = 700) -> str:
    return (v if isinstance(v, str) else "").strip()[:limit]


def parse_open(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise CoachInvalid("not an object")
    hints = [_s(h, 400) for h in (raw.get("hints") or []) if _s(h, 400)][:MAX_HINT]
    out = {"intro": _s(raw.get("intro")), "task": _s(raw.get("task")),
           "starter": _s(raw.get("starter"), 300), "example": _s(raw.get("example"), 400),
           "hints": hints}
    if not out["task"]:
        raise CoachInvalid("task missing")
    if len(hints) < MAX_HINT:
        raise CoachInvalid("need 3 hints")
    return out


def parse_check(raw: dict) -> dict:
    if not isinstance(raw, dict) or raw.get("verdict") not in VERDICTS:
        raise CoachInvalid("bad verdict")
    feedback = _s(raw.get("feedback"))
    if not feedback:
        raise CoachInvalid("feedback missing")
    return {"verdict": raw["verdict"], "feedback": feedback,
            "next_prompt": _s(raw.get("next_prompt"), 400)}
