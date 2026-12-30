"""Topic offers, timed writing sessions, drafts and submission.

The server owns the clock: the deadline is fixed when writing starts, and saves that
arrive after deadline + GRACE are refused, so closing the tablet never pauses the timer.
Drafts carry a revision number; a save based on an older revision gets the server copy
back instead of overwriting it.
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

import yaml

from wcoach.coach import lost_text
from wcoach.moves import PLAN, clean_plan
from wcoach.rubric import GENRES, Genre
from wcoach.schedule import Topic, pick_offers, remaining, week_start, writable_today
from wcoach.store import Store

GRACE = timedelta(seconds=10)
MAX_CHARS = 20_000
CLOCK_SLACK = timedelta(minutes=1)  # how far ahead the tablet's clock may run
WORTH_KEEPING = 20  # words; below this, deleting most of a draft is just starting over
OPEN_STATUSES = ("writing", "assessing", "assess_failed", "coaching", "revising",
                 "reassessing", "reassess_failed")
TIMER_PRESETS = (42, 30, 15)


class WritingError(Exception):
    """Base for refusals the API reports to the client."""
    code = "invalid"


class NotFound(WritingError):
    code = "not_found"


class NotAllowed(WritingError):
    code = "not_allowed"


def longest(*texts: str | None) -> str:
    """The text with the most words; the first one wins a tie."""
    return max((t or "" for t in texts), key=lambda t: len(t.split()))


class LostText(WritingError):
    """Most of the writing is gone, which is far more often a slip than a choice."""
    code = "lost_text"


class NothingWritten(WritingError):
    """A blank page is only accepted when time is up, or it would be a way to swap topics."""
    code = "blank"


class Closed(WritingError):
    """The writing window is over; the essay has been (or is being) submitted."""
    code = "closed"


@dataclass
class Conflict(WritingError):
    server_text: str
    server_rev: int
    code = "conflict"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def load_bank(path: Path) -> list[Topic]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: list[Topic] = []
    seen: set[str] = set()
    for t in raw.get("topics") or []:
        tid, genre = str(t["id"]), str(t["genre"])
        if genre not in GENRES:
            raise ValueError(f"topic {tid}: unknown genre {genre}")
        if tid in seen:
            raise ValueError(f"duplicate topic id {tid}")
        seen.add(tid)
        out.append(Topic(tid, genre, str(t["title"]).strip(), str(t["prompt"]).strip()))
    return out


class WritingService:
    def __init__(self, store: Store, tz: ZoneInfo, *, default_quota: dict[str, int],
                 default_timer_min: int, default_daily_max: int,
                 clock: Callable[[], datetime] = utcnow,
                 rng: random.Random | None = None) -> None:
        self.store = store
        self.tz = tz
        self.clock = clock
        self.rng = rng or random.Random()
        self._default_quota = default_quota
        self._default_timer = default_timer_min
        self._default_daily_max = default_daily_max

    # ---- parent-adjustable settings ----------------------------------------------------

    def quota(self) -> dict[Genre, int]:
        q = self.store.get_setting("quota") or self._default_quota
        return {g: int(q.get(g, 0)) for g in GENRES}

    def set_quota(self, quota: dict[Genre, int]) -> None:
        self.store.set_setting("quota", {g: int(quota.get(g, 0)) for g in GENRES})

    def timer_min(self) -> int:
        return int(self.store.get_setting("timer_min", self._default_timer))

    def set_timer(self, minutes: int) -> None:
        if not 5 <= minutes <= 120:
            raise ValueError("timer must be 5-120 minutes")
        self.store.set_setting("timer_min", minutes)

    def daily_max(self) -> int:
        return int(self.store.get_setting("daily_max", self._default_daily_max))

    def set_daily_max(self, n: int) -> None:
        if not 0 <= n <= 5:
            raise ValueError("daily max must be 0-5")
        self.store.set_setting("daily_max", n)

    # ---- topics ------------------------------------------------------------------------

    def sync_topics(self, bank: list[Topic]) -> None:
        with self.store.tx() as db:
            db.execute("UPDATE topics SET active = 0 WHERE source = 'bank'")
            for t in bank:
                db.execute(
                    "INSERT INTO topics(id, genre, title, prompt, source, active) "
                    "VALUES(?, ?, ?, ?, 'bank', 1) ON CONFLICT(id) DO UPDATE SET "
                    "genre = excluded.genre, title = excluded.title, prompt = excluded.prompt,"
                    " active = 1", (t.id, t.genre, t.title, t.prompt))

    def assign_topic(self, genre: Genre, title: str, prompt: str) -> Topic:
        """A parent-set topic replaces the next offers until it is used."""
        if genre not in GENRES:
            raise ValueError(f"unknown genre {genre}")
        tid = f"parent-{int(self.clock().timestamp())}"
        with self.store.tx() as db:
            db.execute("INSERT INTO topics(id, genre, title, prompt, source, active) "
                       "VALUES(?, ?, ?, ?, 'parent', 0)", (tid, genre, title, prompt))
        self.store.set_setting("assigned_topic", tid)
        self.store.set_setting("offers", None)
        return Topic(tid, genre, title, prompt)

    def topic(self, tid: str) -> Topic | None:
        r = self.store.one("SELECT * FROM topics WHERE id = ?", (tid,))
        return Topic(r["id"], r["genre"], r["title"], r["prompt"]) if r else None

    # ---- week / day state --------------------------------------------------------------

    def local_date(self, now: datetime | None = None) -> date:
        return (now or self.clock()).astimezone(self.tz).date()

    def week_progress(self, now: datetime | None = None) -> dict:
        today = self.local_date(now)
        ws = week_start(today)
        rows = self.store.all("SELECT genre, local_date FROM essays WHERE week_start = ? "
                              "AND status != 'blank'",
                              (ws.isoformat(),))
        done = [r["genre"] for r in rows]
        left = remaining(self.quota(), done)
        written_today = sum(1 for r in rows if r["local_date"] == today.isoformat())
        return {"week_start": ws.isoformat(), "quota": self.quota(), "done": done,
                "left": left, "written_today": written_today}

    def open_essay(self) -> dict | None:
        marks = ",".join("?" * len(OPEN_STATUSES))
        r = self.store.one(f"SELECT * FROM essays WHERE status IN ({marks}) "
                           "ORDER BY id DESC LIMIT 1", OPEN_STATUSES)
        return dict(r) if r else None

    def offers(self, now: datetime | None = None) -> list[Topic]:
        """Today's offers, kept stable across refreshes for the same day and quota state."""
        now = now or self.clock()
        prog = self.week_progress(now)
        assigned = self.store.get_setting("assigned_topic")
        if assigned:
            t = self.topic(assigned)
            if t:
                return [t]
        key = f"{self.local_date(now).isoformat()}|{sorted(prog['left'].items())}"
        cached = self.store.get_setting("offers")
        if cached and cached.get("key") == key:
            topics = [self.topic(tid) for tid in cached["ids"]]
            if all(topics):
                return topics  # type: ignore[return-value]
        bank = [Topic(r["id"], r["genre"], r["title"], r["prompt"]) for r in
                self.store.all("SELECT * FROM topics WHERE active = 1 AND source = 'bank'")]
        last_used = {r["topic_id"]: parse(r["started"]) for r in self.store.all(
            "SELECT topic_id, MAX(started_at) AS started FROM essays "
            "WHERE status != 'blank' GROUP BY topic_id")}
        picked = pick_offers(prog["left"], bank, last_used, self.rng, n=3, now=now)
        self.store.set_setting("offers", {"key": key, "ids": [t.id for t in picked]})
        return picked

    def today(self, now: datetime | None = None) -> dict:
        now = now or self.clock()
        essay = self.open_essay()
        prog = self.week_progress(now)
        if essay:
            return {"mode": essay["status"], "essay_id": essay["id"], "week": prog}
        if not writable_today(prog["written_today"], self.daily_max(), prog["left"]):
            week_left = any(v > 0 for v in prog["left"].values())
            last = self.store.one("SELECT id FROM essays WHERE local_date = ? AND "
                                  "status != 'blank' ORDER BY id DESC LIMIT 1",
                                  (self.local_date(now).isoformat(),))
            return {"mode": "done_today" if week_left else "week_done", "week": prog,
                    "last_essay_id": last["id"] if last else None}
        topics = self.offers(now)
        written = {r["topic_id"]: r["day"] for r in self.store.all(
            "SELECT topic_id, MAX(local_date) AS day FROM essays WHERE status != 'blank' "
            "GROUP BY topic_id")}
        return {"mode": "offers", "week": prog, "timer_min": self.timer_min(),
                "offers": [{"id": t.id, "genre": t.genre, "title": t.title,
                            "prompt": t.prompt, "written_before": written.get(t.id)}
                           for t in topics]}

    # ---- writing -----------------------------------------------------------------------

    def start(self, topic_id: str, now: datetime | None = None) -> dict:
        now = now or self.clock()
        current = self.open_essay()
        if current:
            if current["status"] == "writing" and current["topic_id"] == topic_id:
                return current  # double tap / retry: same essay back
            raise NotAllowed("another essay is still open")
        state = self.today(now)
        if state["mode"] != "offers" or topic_id not in {o["id"] for o in state["offers"]}:
            raise NotAllowed("topic not on offer")
        t = self.topic(topic_id)
        assert t is not None
        minutes = self.timer_min()
        today = self.local_date(now)
        with self.store.tx() as db:
            cur = db.execute(
                "INSERT INTO essays(topic_id, genre, title, prompt, local_date, week_start, "
                "timer_min, started_at, deadline_at, status) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 'writing')",
                (t.id, t.genre, t.title, t.prompt, today.isoformat(),
                 week_start(today).isoformat(), minutes, iso(now),
                 iso(now + timedelta(minutes=minutes))))
            essay_id = cur.lastrowid
        if self.store.get_setting("assigned_topic") == topic_id:
            self.store.set_setting("assigned_topic", None)
        self.store.set_setting("offers", None)
        return self.essay(essay_id)

    def essay(self, essay_id: int) -> dict:
        r = self.store.one("SELECT * FROM essays WHERE id = ?", (essay_id,))
        if r is None:
            raise NotFound(f"essay {essay_id}")
        return dict(r)

    def save_draft(self, essay_id: int, text: str, rev: int,
                   now: datetime | None = None) -> int:
        """Store text if rev matches the server's; return the new revision number."""
        now = now or self.clock()
        if len(text) > MAX_CHARS:
            raise WritingError("text too long")
        with self.store.tx() as db:
            r = db.execute("SELECT status, deadline_at, draft_text, draft_kept, draft_rev "
                           "FROM essays WHERE id = ?", (essay_id,)).fetchone()
            if r is None:
                raise NotFound(f"essay {essay_id}")
            if r["status"] != "writing" or now > parse(r["deadline_at"]) + GRACE:
                raise Closed("writing time is over")
            if rev != r["draft_rev"]:
                raise Conflict(r["draft_text"], r["draft_rev"])
            if text == r["draft_text"]:
                return r["draft_rev"]
            kept = longest(text, r["draft_text"], r["draft_kept"])
            db.execute("UPDATE essays SET draft_text = ?, draft_kept = ?, "
                       "draft_rev = draft_rev + 1 WHERE id = ?", (text, kept, essay_id))
            return r["draft_rev"] + 1

    def save_plan(self, essay_id: int, fields: object) -> list[str]:
        """The few words jotted down before writing. Allowed only while writing."""
        e = self.essay(essay_id)
        if e["status"] != "writing":
            raise Closed("writing time is over")
        try:
            answers = clean_plan(e["genre"], fields)
        except ValueError as exc:
            raise WritingError(str(exc)) from exc
        self.store.exec(
            "INSERT INTO essay_plans(essay_id, fields, saved_at) VALUES(?, ?, ?) "
            "ON CONFLICT(essay_id) DO UPDATE SET fields = excluded.fields",
            (essay_id, json.dumps(answers, ensure_ascii=False), iso(self.clock())))
        return answers

    def plan_view(self, essay_id: int, genre: str) -> dict:
        r = self.store.one("SELECT fields FROM essay_plans WHERE essay_id = ?", (essay_id,))
        return {"questions": list(PLAN[genre]), "answers": json.loads(r["fields"]) if r else None}

    def record_minute(self, essay_id: int, phase: str, minute: int, words: int,
                      paste_attempts: int, paste_chars: int) -> None:
        if phase not in ("draft", "revision") or not 0 <= minute <= 600:
            raise WritingError("bad minute record")
        self.essay(essay_id)
        self.store.exec(
            "INSERT INTO essay_minutes(essay_id, phase, minute, words, paste_attempts, "
            "paste_chars) VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(essay_id, phase, minute) "
            "DO UPDATE SET words = excluded.words, paste_attempts = excluded.paste_attempts,"
            " paste_chars = excluded.paste_chars",
            (essay_id, phase, minute, max(0, words), max(0, paste_attempts),
             max(0, paste_chars)))

    def open_self_check(self, essay_id: int) -> None:
        """Remember when the child began checking and what the draft said then, so the
        report can tell what the check changed. Opening it again keeps the first record."""
        with self.store.tx() as db:
            r = db.execute("SELECT status, draft_text FROM essays WHERE id = ?",
                           (essay_id,)).fetchone()
            if r is None:
                raise NotFound(f"essay {essay_id}")
            if r["status"] != "writing":
                raise Closed("writing time is over")
            db.execute("INSERT INTO self_checks(essay_id, opened_at, text_before) "
                       "VALUES(?, ?, ?) ON CONFLICT(essay_id) DO NOTHING",
                       (essay_id, iso(self.clock()), r["draft_text"]))

    def submit(self, essay_id: int, kind: str = "manual",
               now: datetime | None = None, rev: int | None = None,
               short_ok: bool = False) -> bool:
        """Freeze the draft and move on to assessment. Returns False if already submitted.
        With rev, the hand-in is refused unless the server copy is the one the client saw.
        A hand-in after the deadline (plus grace) is recorded as a timeout.
        Before the deadline a draft that lost most of its text needs short_ok; a blank one
        is never handed in while there is an earlier text to use."""
        now = now or self.clock()
        with self.store.tx() as db:
            r = db.execute("SELECT status, deadline_at, draft_text, draft_kept, draft_rev "
                           "FROM essays WHERE id = ?", (essay_id,)).fetchone()
            if r is None:
                raise NotFound(f"essay {essay_id}")
            if r["status"] != "writing":
                return False
            if rev is not None and rev != r["draft_rev"]:
                raise Conflict(r["draft_text"] or "", r["draft_rev"])
            if now > parse(r["deadline_at"]) + GRACE:
                kind = "timeout"
            text, kept = r["draft_text"], r["draft_kept"] or ""
            left = parse(r["deadline_at"]) - now
            if (not short_ok and left > timedelta(0)
                    and len(kept.split()) >= WORTH_KEEPING and lost_text(kept, text)):
                raise LostText("most of the draft is gone")
            if not text.strip() and left > (CLOCK_SLACK if short_ok else timedelta(0)):
                raise NothingWritten("nothing written yet")
            db.execute("UPDATE essays SET status = 'assessing', draft_text = ?, "
                       "submitted_at = ?, submit_kind = ? WHERE id = ?",
                       (text if text.strip() else kept, iso(now), kind, essay_id))
        return True

    def close_blank(self, essay_id: int) -> bool:
        """Close a piece with nothing in it. A topic the parent set goes back on offer unless
        a newer one is waiting; returns True if it did."""
        topic_id = self.essay(essay_id)["topic_id"]
        with self.store.tx() as db:
            db.execute("UPDATE essays SET status = 'blank', error = NULL WHERE id = ?",
                       (essay_id,))
            t = self.store.one("SELECT source FROM topics WHERE id = ?", (topic_id,))
            again = bool(t) and t["source"] == "parent" and not self.store.get_setting(
                "assigned_topic")
            if again:
                self.store.set_setting("assigned_topic", topic_id)
            self.store.set_setting("offers", None)
        return again

    def autosubmit_due(self, now: datetime | None = None) -> list[int]:
        now = now or self.clock()
        due = [r["id"] for r in self.store.all(
            "SELECT id, deadline_at FROM essays WHERE status = 'writing'")
            if now > parse(r["deadline_at"]) + GRACE]
        return [eid for eid in due if self.submit(eid, "timeout", now)]
