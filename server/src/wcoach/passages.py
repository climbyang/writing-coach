"""Places in an essay that the child corrects: choosing them and keeping track of them while
the text around them changes. Pure functions over (start, end) character spans."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

Span = tuple[int, int]
MAX_PASSAGE_WORDS = 90
MAX_TARGETS = 4
# A sentence runs to closing punctuation followed by space, or to the end of the line.
_SENTENCE = re.compile(r"\S(?:[^\n]*?[.!?]+[\"”’')\]]*(?=\s|$)|[^\n]*)")


def sentences(text: str) -> list[Span]:
    return [(m.start(), m.start() + len(m.group().rstrip())) for m in _SENTENCE.finditer(text)]


def overlap(a: Span, b: Span) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def whole_sentences(text: str, start: int, end: int) -> Span:
    """Grow a span to the sentences it touches."""
    hit = [s for s in sentences(text) if overlap(s, (start, max(end, start + 1)))]
    return (min(start, hit[0][0]), max(end, hit[-1][1])) if hit else (start, end)


def best_window(text: str, targets: list[Span], avoid: list[Span]) -> Span | None:
    """The run of sentences, within one paragraph and clear of avoid, that holds the most
    targets while staying short enough to edit. Shorter wins a tie."""
    sents = sentences(text)
    best: tuple[tuple[int, int], Span] | None = None
    for i in range(len(sents)):
        for j in range(i, len(sents)):
            win = (sents[i][0], sents[j][1])
            body = text[win[0]:win[1]]
            words = len(body.split())
            if j > i and ("\n" in body or words > MAX_PASSAGE_WORDS):
                break
            n = sum(1 for t in targets if win[0] <= t[0] and t[1] <= win[1])
            if j > i and n > MAX_TARGETS:
                break
            if n == 0 or any(overlap(win, a) for a in avoid):
                continue
            rank = (n, -words)
            if best is None or rank > best[0]:
                best = (rank, win)
    return best[1] if best else None


def follow(span: Span, edited: Span, old: str, new: str, text: str) -> Span:
    """Where span ends up after old (at edited) became new. text is the result."""
    delta = len(new) - len(old)
    if span[1] <= edited[0]:
        return span
    if span[0] >= edited[1]:
        return span[0] + delta, span[1] + delta
    ops = SequenceMatcher(None, old, new, autojunk=False).get_opcodes()

    def move(pos: int, is_end: bool) -> int:
        if pos <= edited[0]:
            return pos
        if pos >= edited[1]:
            return pos + delta
        p = pos - edited[0]
        for tag, i1, i2, j1, j2 in ops:
            if i1 <= p < i2 or (is_end and p == i2):
                return edited[0] + (j1 + p - i1 if tag == "equal" else j2 if is_end else j1)
        return edited[0] + len(new)

    start, end = move(span[0], False), move(span[1], True)
    if start >= end:
        start, end = edited[0], edited[0] + len(new)
    return whole_sentences(text, start, end)


def word_changes(before: str, after: str, limit: int = 5) -> list[str]:
    """Short "old→new" notes for a report."""
    a, b = before.split(), after.split()
    out = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            out.append(f"{' '.join(a[i1:i2]) or '（无）'}→{' '.join(b[j1:j2]) or '（删去）'}")
    return out[:limit] + ([f"等 {len(out)} 处"] if len(out) > limit else [])
