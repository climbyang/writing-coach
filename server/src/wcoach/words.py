"""The child's own spelling words: every word misspelled in a draft becomes a card.

A card is learned after it is spelled right on MASTER_DAYS different days, in the warm-up
(look, cover, write, check) or in a later draft. Misspelling it again in a draft starts it
over: writing it right when it matters is the test.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Callable

from wcoach.store import Store

MASTER_DAYS = 3
WARMUP_SIZE = 5
MIN_LEN = 3
_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")


def card_word(fix: str) -> str | None:
    """The single correctly spelled word a spelling correction teaches, if it is one."""
    w = fix.strip(" .,!?;:\"“”()").replace("’", "'")
    return w.lower() if len(w) >= MIN_LEN and _WORD.fullmatch(w) else None


def words_in(text: str) -> set[str]:
    return {w.replace("’", "'").lower() for w in _WORD.findall(text)}


class WordBook:
    def __init__(self, store: Store, today: Callable[[], date]) -> None:
        self.store = store
        self.today = today

    def cards(self) -> list[dict]:
        """Every card, most often misspelled first."""
        missed: dict[str, list[int]] = {}
        for r in self.store.all("SELECT id, fix FROM essay_errors WHERE habit = 'spelling' "
                                "ORDER BY id"):
            w = card_word(r["fix"])
            if w:
                missed.setdefault(w, []).append(r["id"])
        practice = {r["word"]: r for r in self.store.all("SELECT * FROM word_practice")}
        out = []
        for w, ids in missed.items():
            p = practice.get(w)
            out.append({"word": w, "missed": len(ids), "latest": ids[-1],
                        "streak": p["streak"] if p else 0,
                        "last_day": p["last_day"] if p else None,
                        "mastered": bool(p and p["mastered_at"])})
        return sorted(out, key=lambda c: (-c["missed"], -c["latest"]))

    def warmup(self) -> list[str]:
        """Today's words: ones not yet practised today, closest to learned last."""
        day = self.today().isoformat()
        due = [c for c in self.cards() if not c["mastered"] and c["last_day"] != day]
        due.sort(key=lambda c: (c["streak"], -c["missed"], -c["latest"]))
        return [c["word"] for c in due[:WARMUP_SIZE]]

    def _right(self, word: str, day: str) -> bool:
        """Count one correct day; True when that made the word learned."""
        p = self.store.one("SELECT * FROM word_practice WHERE word = ?", (word,))
        if p and (p["mastered_at"] or p["last_day"] == day):
            return False
        streak = (p["streak"] if p else 0) + 1
        learned = streak >= MASTER_DAYS
        self.store.exec(
            "INSERT INTO word_practice(word, streak, last_day, mastered_at) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(word) DO UPDATE SET streak = excluded.streak, "
            "last_day = excluded.last_day, mastered_at = excluded.mastered_at",
            (word, streak, day, day if learned else None))
        return learned

    def _wrong(self, word: str, day: str) -> None:
        self.store.exec(
            "INSERT INTO word_practice(word, streak, last_day, mastered_at) "
            "VALUES(?, 0, ?, NULL) ON CONFLICT(word) DO UPDATE SET streak = 0, "
            "last_day = excluded.last_day, mastered_at = NULL", (word, day))

    def record(self, answers: list[tuple[str, str]]) -> dict:
        """Mark a warm-up. Words that are not cards are ignored."""
        day = self.today().isoformat()
        known = {c["word"] for c in self.cards()}
        results, learned = [], []
        with self.store.tx():
            for word, typed in answers:
                word = word.lower()
                if word not in known:
                    continue
                ok = typed.strip().replace("’", "'").lower() == word
                if ok and self._right(word, day):
                    learned.append(word)
                if not ok:
                    self._wrong(word, day)
                results.append({"word": word, "ok": ok})
        return {"results": results, "learned": learned}

    def after_draft(self, text: str, misspelled: list[str], cards_before: set[str]) -> list[str]:
        """A new draft is evidence too. misspelled holds the corrections of this draft's
        spelling errors; cards_before the cards that existed before it. Returns the words
        this draft made learned."""
        day = self.today().isoformat()
        wrong = {w for f in misspelled if (w := card_word(f))}
        used = words_in(text)
        learned = []
        with self.store.tx():
            for w in wrong:
                self._wrong(w, day)
            for w in sorted((cards_before & used) - wrong):
                if self._right(w, day):
                    learned.append(w)
        return learned
