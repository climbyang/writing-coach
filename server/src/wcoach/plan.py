"""Choosing this essay's exercises, and the fixed teaching text for rule exercises.

Rule exercises need no model to set up: the child gets a piece of their own writing, the
number of slips in it and a rule shown on an unrelated sentence, and has to find them.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from wcoach.assess import Priority
from wcoach.habits import HABITS, habit_for_skill
from wcoach.passages import (Span, best_window, follow, overlap, sentences,
                              whole_sentences)
from wcoach.scan import Error, locate

MAX_RULE = 2
MAX_THINKING = 1


@dataclass
class Planned:
    kind: str
    skill: str
    habit: str
    quote: str
    why: str
    goal: str
    span: Span
    targets: list[dict] = field(default_factory=list)  # quote + fix; the fix is never shown


def plan(text: str, priorities: list[Priority], errors: list[Error] | None,
         watch: list[str], focus: str = "") -> list[Planned]:
    """At most two rule exercises, watched habits first, then one thinking exercise, on the
    writer's move being practised (focus) when the marker asked for it. It goes last, so
    that earlier fixes can never remove what a rule exercise asks for."""
    if errors is None:  # the scan failed: fall back on what the marker noticed
        errors = [Error(h, p.quote, "", p.start, p.end) for p in priorities
                  if p.kind == "mechanical" and (h := habit_for_skill(p.skill))]
    by_habit: dict[str, list[Error]] = {}
    for e in errors:
        by_habit.setdefault(e.habit, []).append(e)
    order = [h for h in watch if h in by_habit]
    order += sorted((h for h in by_habit if h not in order), key=lambda h: (
        HABITS[h].broad, -len(by_habit[h])))

    out: list[Planned] = []
    used: list[Span] = []
    for hid in order:
        if len(out) == MAX_RULE:
            break
        spans = [(e.start, e.end) for e in by_habit[hid]]
        win = best_window(text, spans, used)
        if win is None:
            continue
        used.append(win)
        inside = [e for e in by_habit[hid] if win[0] <= e.start and e.end <= win[1]]
        h = HABITS[hid]
        out.append(Planned("mechanical", hid, hid, inside[0].quote, h.rule, h.label, win,
                           [{"quote": e.quote, "fix": e.fix} for e in inside]))

    thinking = sorted((p for p in priorities if p.kind == "thinking"),
                      key=lambda p: p.skill != focus)
    if not out and not thinking:
        thinking = priorities
    for p in thinking[:MAX_THINKING if out else 2]:
        span = whole_sentences(text, p.start, p.end)
        if any(q.kind == "thinking" and overlap(q.span, span) for q in out):
            continue
        out.append(Planned("thinking", p.skill, "", p.quote, p.why, p.goal, span))
    return out


def _fixed_in_place(text: str, t: dict, span: Span) -> bool:
    """The old words still match because the correction only added to them ("Tom" -> "Tom.")."""
    seen: set[Span] = set()
    while t["quote"] in t["fix"] and (s := locate(text, t["fix"], seen)):
        if s[0] <= span[0] and span[1] <= s[1]:
            return True
        seen.add(s)
    return False


def remaining_targets(passage: str, targets: list[dict]) -> list[dict]:
    taken: set[Span] = set()
    out = []
    for t in targets:
        span = locate(passage, t["quote"], taken)
        if span:
            taken.add(span)
            if not _fixed_in_place(passage, t, span):
                out.append({**t, "span": span})
    return out


def reworded(text: str, targets: list[dict]) -> list[dict]:
    """The slips whose words are gone from text without the expected correction: the child
    wrote something else there, which may or may not be right."""
    taken: set[Span] = set()
    fixes: set[Span] = set()
    out = []
    for t in targets:
        if span := locate(text, t["quote"], taken):
            taken.add(span)
        elif t["fix"] and (span := locate(text, t["fix"], fixes)):
            fixes.add(span)
        else:
            out.append(t)
    return out


def renew_targets(stored: list[dict], passage: str, text: str,
                  found: list[Error] | None) -> list[dict]:
    """The exercise's slips after passage became text and some are still wrong. found is a new
    scan of text, None if it failed. Reworded slips give way to what the scan found or, when
    that leaves nothing to look for, to the new words in the same place."""
    lost = reworded(text, remaining_targets(passage, stored))
    known = [t["span"] for t in remaining_targets(text, stored)]
    fresh = [{"quote": e.quote, "fix": e.fix} for e in found or []
             if not any(overlap((e.start, e.end), k) for k in known)]
    if found is None or not (known or fresh):
        for t in lost:
            s, e = follow(t["span"], (0, len(passage)), passage, text, text)
            if all(x["quote"] != text[s:e] for x in fresh):
                fresh.append({"quote": text[s:e], "fix": t["fix"]})
    if not fresh:
        return stored
    gone = [t["quote"] for t in lost]
    keep = []
    for t in stored:
        if t["quote"] in gone:
            gone.remove(t["quote"])
        else:
            keep.append(t)
    return keep + fresh


def gives_away(reply: str, fixes: list[str]) -> bool:
    """True if a reply spells out a correct word, also in parts ("en-vi-ron-ment")."""
    squashed = "".join(c for c in reply.lower() if c.isalpha())
    return any((w := "".join(c for c in f.lower() if c.isalpha())) and w in squashed
               for f in fixes)


ALL_FIXED = "You found and fixed every place in this part. Great checking! ✅"


def still_to_fix(n: int) -> str:
    """Stands in for a reply that gave the answer away."""
    return (f"Good try! {'1 place still needs' if n == 1 else f'{n} places still need'} fixing. "
            "Read slowly and look at each word again. 🔍")


def rule_view(habit: str, passage: str, targets: list[dict], hint_level: int) -> dict:
    """What the child sees for a rule exercise; hints narrow down, never correct."""
    h = HABITS[habit]
    left = remaining_targets(passage, targets)
    n = len(left)
    if n:
        task = (f"There {'is 1 place' if n == 1 else f'are {n} places'} to fix in this part of "
                "your writing. Find " + ("it" if n == 1 else "them") +
                " and change your own words in the box.")
    else:
        task = "Read this part once more and check it against the rule."
    hints = [h.check]
    if left:
        starts = []
        for s, e in sentences(passage):
            if any(overlap((s, e), t["span"]) for t in left):
                starts.append("“" + " ".join(passage[s:e].split()[:4]) + "…”")
        hints.append("Look in the sentence that starts " + " and the one that starts ".join(starts))
        hints.append("Look closely at: " + ", ".join(f"“{t['quote']}”" for t in left))
    return {"intro": h.rule, "task": task, "starter": "", "example": "",
            "wrong": h.wrong, "right": h.right, "label": h.label,
            "hints": hints[:hint_level]}
