"""From submitted draft to finished revision: assessment, exercises, rewrite, reassessment.

Model calls run as background tasks after submission so the tablet can poll; a failure
leaves a retryable status ("assess_failed" / "reassess_failed") and a parent alert,
never a page stuck on "assessing". Names are redacted before text leaves the house.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from itertools import takewhile
from typing import Awaitable, Callable, Coroutine

from wcoach import coach, plan, scan, schemas
from wcoach.assess import Assessment, AssessInvalid, build_request, consensus, validate
from wcoach.llm import LLMBadReply, LLMError, Provider, UsageGuard
from wcoach.habits import HABITS, HabitBook
from wcoach.moves import MoveBook
from wcoach.passages import follow
from wcoach.redact import redact, restore_obj
from wcoach.report import failure_zh, same_text
from wcoach.rewards import Rewards
from wcoach.rubric import CRITERIA
from wcoach.store import Store
from wcoach.words import WordBook
from wcoach.writing import (MAX_CHARS, Closed, Conflict, LostText, NotAllowed, NotFound,
                            WritingError, WritingService, iso, longest)

log = logging.getLogger(__name__)

Notify = Callable[[str], Awaitable[None]]


# The model sometimes breaks its own JSON; each extra try costs the child under a minute.
ASSESS_TRIES = 3
SCAN_TRIES = 2
RESCAN_TIMEOUT_S = 12  # the child is waiting for an answer
BACKFILL_MAX = 10  # earlier pieces scanned after a restart, newest first
HISTORY = 6        # earlier drafts whose feedback the marker is told about


class TeacherBusy(WritingError):
    code = "teacher_busy"


class Unchanged(WritingError):
    code = "unchanged"


@dataclass(frozen=True)
class FlowConfig:
    year_target: int
    redact_names: dict[str, str]
    assess_model: str
    coach_model: str
    assess_timeout_s: float = 180.0
    coach_timeout_s: float = 30.0
    assess_samples: int = 1
    scan_samples: int = 1


class Flow:
    def __init__(self, store: Store, writing: WritingService, provider: Provider,
                 guard: UsageGuard, cfg: FlowConfig, notify: Notify,
                 clock: Callable[[], datetime]) -> None:
        self.store = store
        self.writing = writing
        self.provider = provider
        self.guard = guard
        self.cfg = cfg
        self.notify = notify
        self.clock = clock
        self.habits = HabitBook(store)
        self.moves = MoveBook(store)
        self.words = WordBook(store, writing.local_date)
        self.rewards = Rewards(store, writing, self.habits, self.moves, self.words, notify,
                               clock)
        self._tasks: set[asyncio.Task] = set()
        self._running: set[int] = set()

    # ---- background scheduling ----------------------------------------------------------

    def schedule_assessment(self, essay_id: int) -> None:
        if essay_id in self._running:
            return
        self._running.add(essay_id)
        self._spawn(self._run(essay_id))

    def _spawn(self, job: Coroutine) -> None:
        task = asyncio.get_running_loop().create_task(job)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, essay_id: int) -> None:
        try:
            await self.process(essay_id)
        finally:
            self._running.discard(essay_id)

    def resume_pending(self) -> None:
        """After a restart, pick up essays whose assessment was in flight."""
        for r in self.store.all("SELECT id FROM essays WHERE status IN "
                                "('assessing', 'reassessing')"):
            self.schedule_assessment(r["id"])
        missing = [r["id"] for r in self.store.all(
            "SELECT id FROM essays WHERE status IN ('coaching', 'revising', 'done') AND "
            "draft_text != '' AND id NOT IN (SELECT essay_id FROM error_scans) "
            "ORDER BY id DESC LIMIT ?", (BACKFILL_MAX,))]
        if missing:
            self._spawn(self._backfill(missing))

    async def _backfill(self, essay_ids: list[int]) -> None:
        """Scan pieces that have no error record yet, so the watch list has its history."""
        for essay_id in essay_ids:
            text = self.writing.essay(essay_id)["draft_text"]
            errors = await self._scan(essay_id, text)
            if errors is not None:
                with self.store.tx() as db:
                    self._store_scan(db, essay_id, text, errors)
                log.info("essay %s scanned: %s errors", essay_id, len(errors))

    async def wait_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ---- model calls --------------------------------------------------------------------

    async def _call(self, system: str, user: str, model: str, timeout: float,
                    schema: dict, think: bool = True) -> dict:
        """The only path to the model: every outgoing field (essay, titles, quotes, earlier
        answers) is redacted here, and names are restored in the reply."""
        self.guard.charge()
        red, mapping = redact(user, self.cfg.redact_names)
        raw = await self.provider.complete_json(system, red, model=model, timeout=timeout,
                                                think=think, schema=schema)
        return restore_obj(raw, mapping)  # type: ignore[return-value]

    async def process(self, essay_id: int) -> None:
        e = self.writing.essay(essay_id)
        if e["status"] == "assessing":
            version, text, ok_status, fail_status = "draft", e["draft_text"], "coaching", \
                "assess_failed"
        elif e["status"] == "reassessing":
            version, text, ok_status, fail_status = "revision", e["revision_text"] or "", \
                "done", "reassess_failed"
        else:
            return
        if version == "draft" and not text.strip():
            again = self.writing.close_blank(essay_id)
            await self.notify(f"ℹ️ 作文 #{essay_id}《{e['title']}》到时间一个字也没写，已直接关闭："
                              "不点评，不计入本周篇数。"
                              + ("你指定的题目会再次出现。" if again else "孩子可以重新选题。"))
            return
        try:
            if version == "revision" and self._reuse_unchanged(e):
                self._set_status(essay_id, ok_status, None)
                await self._reward(essay_id)
                return
            errors: list[scan.Error] | None = None
            focus = self.moves.goal(e["genre"], before=essay_id)
            if version == "draft":
                unchecked = self._before_self_check(essay_id, text)
                marked, errors, earlier = await asyncio.gather(
                    self._assess(e, text), self._scan(essay_id, text),
                    self._scan(essay_id, unchecked) if unchecked else _nothing(),
                    return_exceptions=True)
                for r in (marked, errors, earlier):
                    if isinstance(r, BaseException):
                        raise r
                assessment = marked
            else:
                assessment = await self._assess(e, text)
            cards = {c["word"] for c in self.words.cards()}
            with self.store.tx() as db:
                db.execute(
                    "INSERT INTO assessments(essay_id, version, model, prompt_version, "
                    "rubric_version, result_json, score, max_assessed, max_full, created_at)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(essay_id, version) DO "
                    "UPDATE SET model = excluded.model, result_json = excluded.result_json, "
                    "score = excluded.score, max_assessed = excluded.max_assessed, "
                    "prompt_version = excluded.prompt_version, created_at = excluded.created_at",
                    (essay_id, version, self.cfg.assess_model, assessment.prompt_version,
                     assessment.rubric_version, assessment.to_json(),
                     assessment.total.score if assessment.total else None,
                     assessment.total.max_assessed if assessment.total else None,
                     sum(c.max for c in CRITERIA[e["genre"]]), iso(self.clock())))
                if version == "draft":
                    if errors is not None:
                        self._store_scan(db, essay_id, text, errors)
                    if unchecked is None or (errors is not None and earlier is not None):
                        db.execute("UPDATE self_checks SET caught = ? WHERE essay_id = ?",
                                   (scan.caught(earlier, errors, text) if unchecked else 0,
                                    essay_id))
                    # Corrections go straight into a copy; the draft itself never changes.
                    db.execute("UPDATE essays SET revision_text = draft_text, "
                               "revision_rev = 0 WHERE id = ?", (essay_id,))
                    db.execute("DELETE FROM exercises WHERE essay_id = ?", (essay_id,))
                    todo = plan.plan(text, assessment.priorities, errors,
                                     self.habits.shown_habits(e["genre"], before=essay_id),
                                     focus["id"] if focus else "")
                    for seq, p in enumerate(todo, start=1):
                        db.execute(
                            "INSERT INTO exercises(essay_id, seq, skill, kind, quote, why, "
                            "status, habit, span_start, span_end, targets, passage) "
                            "VALUES(?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)",
                            (essay_id, seq, p.skill, p.kind, p.quote,
                             json.dumps({"why": p.why, "goal": p.goal}, ensure_ascii=False),
                             p.habit, *p.span, json.dumps(p.targets, ensure_ascii=False),
                             text[p.span[0]:p.span[1]]))
            if version == "draft":
                if errors is not None:
                    self.rewards.words_learned(self.words.after_draft(
                        text, [x.fix for x in errors if x.habit == "spelling"], cards))
                await self._open_all(essay_id)
            self._set_status(essay_id, ok_status, None)
            await self._reward(essay_id)
        except Exception as exc:  # any failure must leave a retryable state, never "assessing"
            known = isinstance(exc, (LLMError, AssessInvalid))
            if isinstance(exc, LLMError):
                log.warning("assessment of essay %s failed: %s: %s", essay_id,
                            type(exc).__name__, exc)
            elif known:  # validation messages can echo reply text, so log the type only
                log.warning("assessment of essay %s failed: %s", essay_id, type(exc).__name__)
            else:
                log.exception("assessment of essay %s crashed", essay_id)
            reason = str(exc)[:200] if known else type(exc).__name__
            self._set_status(essay_id, fail_status, reason)
            await self.notify(f"⚠️ 作文 #{essay_id}《{e['title']}》AI "
                              f"{'点评' if version == 'draft' else '重评'}失败，作文已保存。\n"
                              f"{failure_zh(reason)}")

    async def _reward(self, essay_id: int) -> None:
        """Stars are a bonus: trouble here must never cost the child their feedback."""
        try:
            self.rewards.essay(essay_id)
            await self.rewards.issue_cards()
        except Exception:
            log.exception("rewards for essay %s failed", essay_id)

    def _before_self_check(self, essay_id: int, text: str) -> str | None:
        """The draft as it stood before the self-check, if the check changed any words."""
        r = self.store.one("SELECT text_before FROM self_checks WHERE essay_id = ?",
                           (essay_id,))
        return r["text_before"] if r and r["text_before"].split() != text.split() else None

    def _earlier(self, essay_id: int) -> dict:
        """What recent feedback praised and asked for, so the marker does not repeat itself."""
        rows = [json.loads(r["result_json"]) for r in self.store.all(
            "SELECT result_json FROM assessments WHERE version = 'draft' AND essay_id < ? "
            "ORDER BY essay_id DESC LIMIT ?", (essay_id, HISTORY))]
        skills = Counter(p["skill"] for a in rows for p in a["priorities"])
        return {"praised": [s["comment"][:200] for a in rows[:3] for s in a["strengths"]],
                "worked_on": [{"skill": k, "times": n} for k, n in skills.most_common(8)]}

    def _reuse_unchanged(self, e: dict) -> bool:
        """Marking the same text twice only measures the marker's noise, so a revision
        identical to the draft keeps the draft's assessment."""
        if not same_text(e):
            return False
        return self.store.exec(
            "INSERT INTO assessments(essay_id, version, model, prompt_version, "
            "rubric_version, result_json, score, max_assessed, max_full, created_at) "
            "SELECT essay_id, 'revision', model, prompt_version, rubric_version, "
            "result_json, score, max_assessed, max_full, ? FROM assessments "
            "WHERE essay_id = ? AND version = 'draft' ON CONFLICT(essay_id, version) "
            "DO NOTHING", (iso(self.clock()), e["id"])).rowcount > 0

    async def _assess(self, e: dict, text: str) -> Assessment:
        n = self.cfg.assess_samples
        results = await asyncio.gather(*(self._assess_once(e, text) for _ in range(n)),
                                       return_exceptions=True)
        runs = [r for r in results if isinstance(r, Assessment)]
        errors = [r for r in results if isinstance(r, BaseException)]
        if not runs:
            raise errors[0]
        if errors:  # fewer markers is better than making the child wait for a retry
            log.warning("essay %s: %s of %s markings failed (%s)", e["id"], len(errors), n,
                        type(errors[0]).__name__)
        return consensus(runs)

    async def _assess_once(self, e: dict, text: str) -> Assessment:
        focus = self.moves.goal(e["genre"], before=e["id"])
        system, user = build_request(e["genre"], self.cfg.year_target, e["title"],
                                     e["prompt"], text, focus["id"] if focus else "",
                                     self._earlier(e["id"]))
        last: Exception | None = None
        for _ in range(ASSESS_TRIES):  # ask again on a malformed reply
            try:
                raw = await self._call(system, user, self.cfg.assess_model,
                                       self.cfg.assess_timeout_s,
                                       schemas.assessment(e["genre"]))
                return validate(raw, e["genre"], text)
            except (LLMBadReply, AssessInvalid) as exc:
                last = exc
        assert last is not None
        raise last

    async def _scan(self, essay_id: int, text: str) -> list[scan.Error] | None:
        """Errors most scans agree on; None when no scan worked. Never raises: the scan
        improves the exercises but must not cost the child their feedback."""
        n = self.cfg.scan_samples
        results = await asyncio.gather(*(self._scan_once(text) for _ in range(n)),
                                       return_exceptions=True)
        runs = [r for r in results if isinstance(r, list)]
        errors = [r for r in results if isinstance(r, BaseException)]
        if errors:
            log.warning("essay %s: %s of %s error scans failed (%s)", essay_id, len(errors), n,
                        type(errors[0]).__name__)
        return scan.agree(runs) if runs else None

    async def _scan_once(self, text: str) -> list[scan.Error]:
        last: Exception | None = None
        for _ in range(SCAN_TRIES):
            try:
                # Listing slips one by one sends a reasoning model round in circles until
                # its token budget is gone; without reasoning it takes seconds.
                raw = await self._call(scan.scan_system(), scan.scan_request(text),
                                       self.cfg.assess_model, self.cfg.assess_timeout_s,
                                       schemas.SCAN, think=False)
                return scan.validate_scan(raw, text)
            except (LLMBadReply, scan.ScanInvalid) as exc:
                last = exc
        assert last is not None
        raise last

    def _store_scan(self, db: sqlite3.Connection, essay_id: int, text: str,
                    errors: list[scan.Error]) -> None:
        db.execute("INSERT OR REPLACE INTO error_scans(essay_id, words, has_speech, model, "
                   "prompt_version, created_at) VALUES(?, ?, ?, ?, ?, ?)",
                   (essay_id, len(text.split()), scan.has_speech(text), self.cfg.assess_model,
                    scan.SCAN_PROMPT_VERSION, iso(self.clock())))
        db.execute("DELETE FROM essay_errors WHERE essay_id = ?", (essay_id,))
        db.executemany("INSERT INTO essay_errors(essay_id, habit, quote, fix, start, end) "
                       "VALUES(?, ?, ?, ?, ?, ?)",
                       [(essay_id, x.habit, x.quote, x.fix, x.start, x.end) for x in errors])

    async def _open_all(self, essay_id: int) -> None:
        ids = [r["id"] for r in self.store.all(
            "SELECT id FROM exercises WHERE essay_id = ? AND habit = '' ORDER BY seq",
            (essay_id,))]
        results = await asyncio.gather(*(self.open_exercise(i) for i in ids),
                                       return_exceptions=True)
        for r in results:  # surface the first failure; successful openings are kept
            if isinstance(r, BaseException):
                raise r

    async def open_exercise(self, ex_id: int) -> dict:
        ex = self._exercise(ex_id)
        if ex["habit"]:
            return {}  # rule exercises are built by plan.rule_view, not by the model
        if ex["last_prompt"]:
            return json.loads(ex["last_prompt"])
        e = self.writing.essay(ex["essay_id"])
        user = coach.open_request(e["genre"], self.cfg.year_target,
                                  e["revision_text"] or e["draft_text"],
                                  self._passage(ex, e), self._ex_payload(ex))
        last: Exception | None = None
        for _ in range(2):
            try:
                raw = await self._call(coach.coach_system(), user, self.cfg.coach_model,
                                       self.cfg.coach_timeout_s, schemas.OPENING)
                opening = coach.parse_open(raw)
                break
            except (LLMBadReply, coach.CoachInvalid) as exc:
                last = exc
        else:
            raise AssessInvalid(f"exercise opening invalid: {last}")
        self.store.exec("UPDATE exercises SET last_prompt = ? WHERE id = ?",
                        (json.dumps(opening, ensure_ascii=False), ex_id))
        return opening

    # ---- exercises ------------------------------------------------------------------------

    def _exercise(self, ex_id: int) -> dict:
        r = self.store.one("SELECT * FROM exercises WHERE id = ?", (ex_id,))
        if r is None:
            raise NotFound(f"exercise {ex_id}")
        return dict(r)

    @staticmethod
    def _passage(ex: dict, e: dict) -> str:
        """The part of the improved text this exercise is about, as it stands now."""
        if ex["span_start"] is None:
            return ex["quote"]  # created before passages existed
        return (e["revision_text"] or e["draft_text"])[ex["span_start"]:ex["span_end"]]

    def _shown(self, ex: dict, passage: str) -> dict | None:
        if ex["habit"]:
            return plan.rule_view(ex["habit"], passage, json.loads(ex["targets"]),
                                  ex["hint_level"])
        if not ex["last_prompt"]:
            return None
        return coach.visible(json.loads(ex["last_prompt"]), ex["kind"], ex["hint_level"])

    @staticmethod
    def _ex_payload(ex: dict) -> dict:
        meta = json.loads(ex["why"])
        if ex["habit"]:
            h = HABITS[ex["habit"]]
            return {"skill": h.label, "kind": ex["kind"], "covers": h.covers, "rule": h.rule}
        return {"skill": ex["skill"], "kind": ex["kind"], "quote": ex["quote"],
                "why": meta.get("why", ""), "goal": meta.get("goal", "")}

    @staticmethod
    def _state(ex: dict) -> coach.ExerciseState:
        return coach.ExerciseState(ex["kind"], ex["status"], ex["hint_level"], ex["attempts"])

    def _transition(self, step, ex: dict) -> coach.ExerciseState:
        try:
            return step(self._state(ex))
        except ValueError as exc:
            raise NotAllowed(str(exc)) from exc

    def _require_coaching(self, essay_id: int) -> dict:
        e = self.writing.essay(essay_id)
        if e["status"] != "coaching":
            raise NotAllowed("not in coaching")
        return e

    async def attempt(self, ex_id: int, text: str, n: int) -> dict:
        text = text.strip()
        if not text or len(text) > coach.MAX_ATTEMPT_CHARS:
            raise WritingError(f"attempt must be 1-{coach.MAX_ATTEMPT_CHARS} characters")
        ex = self._exercise(ex_id)
        prior = self.store.one("SELECT * FROM attempts WHERE exercise_id = ? AND n = ?",
                               (ex_id, n))
        if prior is not None and prior["text"] == text:
            return self.exercise_view(ex_id)  # retried request: same answer back
        if n != ex["attempts"] + 1:
            raise Conflict("", ex["attempts"])
        e = self._require_coaching(ex["essay_id"])
        state = self._state(ex)
        if state.status in ("done", "skipped"):
            raise NotAllowed("exercise finished")
        passage = self._passage(ex, e)
        # After the last hint an unchanged passage may be handed in: the scan can be wrong.
        if coach.same_words(text, passage) and ex["hint_level"] < coach.MAX_HINT:
            raise Unchanged("nothing was changed yet")
        if coach.lost_text(passage, text):
            raise LostText("most of the passage is gone")
        await self.open_exercise(ex_id)
        ex = self._exercise(ex_id)
        previous = [json.loads(r["feedback"])["feedback"] for r in self.store.all(
            "SELECT feedback FROM attempts WHERE exercise_id = ? ORDER BY n", (ex_id,))]
        targets = plan.remaining_targets(passage, json.loads(ex["targets"]))
        user = coach.check_request(
            e["genre"], self.cfg.year_target, self._ex_payload(ex),
            self._shown(ex, passage) or {}, passage,
            [{"quote": t["quote"], "fix": t["fix"]} for t in targets],
            ex["hint_level"], text, previous)
        try:
            result = await self._check(user)
        except (LLMError, coach.CoachInvalid) as exc:
            log.warning("coach check failed for exercise %s: %s", ex_id, type(exc).__name__)
            raise TeacherBusy("the coach model did not answer") from exc
        stored = json.loads(ex["targets"])
        left = plan.remaining_targets(text, targets) + plan.reworded(text, targets)
        if ex["habit"] and result["verdict"] == "partly_correct":
            found = await self._rescan(ex, text)
            stored = plan.renew_targets(stored, passage, text, found)
            counted, left = len(left), plan.remaining_targets(text, stored)
            if found is not None and not left:
                result = {"verdict": "correct", "feedback": plan.ALL_FIXED, "next_prompt": ""}
            elif len(left) != counted:  # the coach's words would name another number
                result = {**result, "feedback": plan.still_to_fix(len(left)), "next_prompt": ""}
        if ex["habit"] == "spelling" and result["verdict"] != "correct":
            if plan.gives_away(result["feedback"] + result["next_prompt"],
                               [t["fix"] for t in left]):
                result = {**result, "feedback": plan.still_to_fix(len(left)), "next_prompt": ""}
        tries = self.store.all("SELECT verdict, hint_level FROM attempts WHERE exercise_id = ? "
                               "ORDER BY n DESC", (ex_id,))
        missed = sum(1 for _ in takewhile(lambda a: a["verdict"] == "try_again" and
                                          a["hint_level"] == ex["hint_level"], tries))
        new = coach.on_attempt(state, result["verdict"], missed)
        with self.store.tx() as db:
            cur = db.execute("SELECT attempts, status FROM exercises WHERE id = ?",
                             (ex_id,)).fetchone()
            if cur["status"] in ("done", "skipped"):
                raise NotAllowed("exercise finished")  # skipped while the model was checking
            if cur["attempts"] != ex["attempts"]:
                raise Conflict("", cur["attempts"])  # a parallel attempt won the race
            db.execute("INSERT INTO attempts(exercise_id, n, text, verdict, feedback, "
                       "hint_level, created_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
                       (ex_id, n, text, result["verdict"],
                        json.dumps({"feedback": result["feedback"],
                                    "next_prompt": result["next_prompt"]}, ensure_ascii=False),
                        ex["hint_level"], iso(self.clock())))
            db.execute("UPDATE exercises SET attempts = ?, status = ?, targets = ?, "
                       "hint_level = MAX(hint_level, ?) WHERE id = ?",
                       (new.attempts, new.status, json.dumps(stored, ensure_ascii=False),
                        new.hint_level, ex_id))
            if result["verdict"] != "try_again" and ex["span_start"] is not None:
                self._write_back(db, ex, passage, text)
        self._maybe_finish_coaching(ex["essay_id"])
        return self.exercise_view(ex_id)

    async def _rescan(self, ex: dict, text: str) -> list[scan.Error] | None:
        """The exercise's kind of slip in the child's new words; None when the scan failed."""
        try:
            found = await asyncio.wait_for(self._scan(ex["essay_id"], text), RESCAN_TIMEOUT_S)
        except asyncio.TimeoutError:
            return None
        return None if found is None else [e for e in found if e.habit == ex["habit"]]

    async def _check(self, user: str) -> dict:
        for last in (False, True):
            try:
                raw = await self._call(coach.coach_system(), user, self.cfg.coach_model,
                                       self.cfg.coach_timeout_s, schemas.VERDICT)
                return coach.parse_check(raw)
            except (LLMBadReply, coach.CoachInvalid):
                if last:
                    raise
        raise AssertionError("unreachable")

    def _write_back(self, db: sqlite3.Connection, ex: dict, old: str, new: str) -> None:
        """Put the corrected passage into the improved text and move the places the other
        exercises point at."""
        whole = db.execute("SELECT revision_text FROM essays WHERE id = ?",
                           (ex["essay_id"],)).fetchone()["revision_text"]
        edited = (ex["span_start"], ex["span_end"])
        if whole[edited[0]:edited[1]] != old:
            raise Conflict("", ex["attempts"])
        whole = whole[:edited[0]] + new + whole[edited[1]:]
        db.execute("UPDATE essays SET revision_text = ?, revision_rev = revision_rev + 1 "
                   "WHERE id = ?", (whole, ex["essay_id"]))
        db.execute("UPDATE exercises SET span_end = ? WHERE id = ?",
                   (edited[0] + len(new), ex["id"]))
        for o in db.execute("SELECT id, span_start, span_end FROM exercises WHERE essay_id = ? "
                            "AND id != ? AND span_start IS NOT NULL",
                            (ex["essay_id"], ex["id"])).fetchall():
            span = follow((o["span_start"], o["span_end"]), edited, old, new, whole)
            db.execute("UPDATE exercises SET span_start = ?, span_end = ? WHERE id = ?",
                       (*span, o["id"]))

    def hint(self, ex_id: int) -> dict:
        ex = self._exercise(ex_id)
        self._require_coaching(ex["essay_id"])
        new = self._transition(coach.on_hint, ex)
        self.store.exec("UPDATE exercises SET hint_level = ? WHERE id = ?",
                        (new.hint_level, ex_id))
        return self.exercise_view(ex_id)

    def skip(self, ex_id: int) -> dict:
        ex = self._exercise(ex_id)
        self._require_coaching(ex["essay_id"])
        new = self._transition(coach.on_skip, ex)
        self.store.exec("UPDATE exercises SET status = ? WHERE id = ?", (new.status, ex_id))
        self._maybe_finish_coaching(ex["essay_id"])
        return self.exercise_view(ex_id)

    def _maybe_finish_coaching(self, essay_id: int) -> None:
        with self.store.tx() as db:
            open_left = db.execute("SELECT COUNT(*) AS c FROM exercises WHERE essay_id = ? "
                                   "AND status IN ('active', 'offer_skip')",
                                   (essay_id,)).fetchone()["c"]
            if open_left == 0:
                db.execute("UPDATE essays SET status = 'revising', revision_text = "
                           "COALESCE(revision_text, draft_text), revision_kept = "
                           "COALESCE(revision_text, draft_text) WHERE id = ? AND "
                           "status = 'coaching'", (essay_id,))

    def exercise_view(self, ex_id: int) -> dict:
        ex = self._exercise(ex_id)
        passage = self._passage(ex, self.writing.essay(ex["essay_id"]))
        shown = self._shown(ex, passage)
        attempts = []
        for r in self.store.all("SELECT * FROM attempts WHERE exercise_id = ? ORDER BY n",
                                (ex_id,)):
            fb = json.loads(r["feedback"])
            attempts.append({"n": r["n"], "text": r["text"], "verdict": r["verdict"],
                             "feedback": fb["feedback"], "next_prompt": fb["next_prompt"]})
        return {"id": ex["id"], "seq": ex["seq"], "skill": ex["skill"], "kind": ex["kind"],
                "quote": ex["quote"], "status": ex["status"], "hint_level": ex["hint_level"],
                "attempts": ex["attempts"], "ready": shown is not None, "shown": shown,
                "passage": passage, "span": [ex["span_start"], ex["span_end"]],
                "history": attempts}

    # ---- revision ---------------------------------------------------------------------

    def save_revision(self, essay_id: int, text: str, rev: int) -> int:
        if len(text) > MAX_CHARS:
            raise WritingError("text too long")
        with self.store.tx() as db:
            r = db.execute("SELECT status, revision_text, revision_kept, revision_rev "
                           "FROM essays WHERE id = ?", (essay_id,)).fetchone()
            if r is None:
                raise NotFound(f"essay {essay_id}")
            if r["status"] != "revising":
                raise Closed("not revising")
            if rev != r["revision_rev"]:
                raise Conflict(r["revision_text"] or "", r["revision_rev"])
            if text == r["revision_text"]:
                return r["revision_rev"]
            kept = longest(text, r["revision_text"], r["revision_kept"])
            db.execute("UPDATE essays SET revision_text = ?, revision_kept = ?, "
                       "revision_rev = revision_rev + 1 WHERE id = ?", (text, kept, essay_id))
            return r["revision_rev"] + 1

    def submit_revision(self, essay_id: int, rev: int | None = None) -> bool:
        with self.store.tx() as db:
            r = db.execute("SELECT status, draft_text, revision_text, revision_rev "
                           "FROM essays WHERE id = ?", (essay_id,)).fetchone()
            if r is None:
                raise NotFound(f"essay {essay_id}")
            if r["status"] != "revising":
                return False
            if rev is not None and rev != r["revision_rev"]:
                raise Conflict(r["revision_text"] or "", r["revision_rev"])
            if coach.lost_text(r["draft_text"], r["revision_text"] or ""):
                raise LostText("most of the piece is gone")
            db.execute("UPDATE essays SET status = 'reassessing', revision_submitted_at = ? "
                       "WHERE id = ?", (iso(self.clock()), essay_id))
        return True

    def retry(self, essay_id: int) -> bool:
        back = {"assess_failed": "assessing", "reassess_failed": "reassessing"}
        e = self.writing.essay(essay_id)
        if e["status"] not in back:
            return False
        self._set_status(essay_id, back[e["status"]], None)
        return True

    def _set_status(self, essay_id: int, status: str, err: str | None) -> None:
        self.store.exec("UPDATE essays SET status = ?, error = ? WHERE id = ?",
                        (status, err, essay_id))

    # ---- views ------------------------------------------------------------------------

    def assessment(self, essay_id: int, version: str) -> dict | None:
        r = self.store.one("SELECT * FROM assessments WHERE essay_id = ? AND version = ?",
                           (essay_id, version))
        return json.loads(r["result_json"]) if r else None

    def child_view(self, essay_id: int) -> dict:
        """Everything the tablet needs; the parent summary stays out."""
        e = self.writing.essay(essay_id)
        out: dict = {"essay": e}
        for version in ("draft", "revision"):
            a = self.assessment(essay_id, version)
            if a:
                a.pop("parent_summary", None)
                a.pop("samples", None)
            out[version] = a
        out["exercises"] = [self.exercise_view(r["id"]) for r in self.store.all(
            "SELECT id FROM exercises WHERE essay_id = ? ORDER BY seq", (essay_id,))]
        out["checklist"] = self.habits.checklist(e["genre"], before=essay_id)
        out["goal"] = self.moves.goal(e["genre"], before=essay_id)
        out["plan"] = self.writing.plan_view(essay_id, e["genre"])
        out["stars"] = self.rewards.for_essay(essay_id)
        sc = self.store.one("SELECT caught FROM self_checks WHERE essay_id = ?", (essay_id,))
        found = self.habits.errors(essay_id)
        if sc and sc["caught"] is not None and found is not None:
            out["caught"] = {"n": sc["caught"], "of": sc["caught"] + len(found)}
        old = self.store.one(
            "SELECT local_date, draft_text, revision_text FROM essays WHERE topic_id = ? AND "
            "id < ? AND status = 'done' ORDER BY id DESC LIMIT 1", (e["topic_id"], essay_id))
        if old and e["status"] == "done":
            out["previous"] = {"local_date": old["local_date"],
                               "text": old["revision_text"] or old["draft_text"]}
        if e["status"] == "revising":
            out["left"] = self._left(essay_id, e["revision_text"] or "")
        if out["draft"] and out["revision"]:
            out["compare"] = compare(out["draft"], out["revision"])
        return out


    def _left(self, essay_id: int, text: str) -> list[dict]:
        """How many slips of each kind are still in the improved text, most first."""
        counts = Counter(x["habit"] for x in scan.still_there(
            text, self.habits.errors(essay_id) or []))
        return [{"label": HABITS[h].label, "n": n} for h, n in counts.most_common(3)]


async def _nothing() -> None:
    return None


def compare(first: dict, second: dict) -> dict:
    before = {c["id"]: c for c in first["criteria"]}
    rows = []
    for c in second["criteria"]:
        b = before.get(c["id"], {})
        rows.append({"id": c["id"], "label": c["label"], "max": c["max"],
                     "before": b.get("level"), "after": c["level"]})
    t1, t2 = first.get("total"), second.get("total")
    return {"criteria": rows, "before": t1, "after": t2}
