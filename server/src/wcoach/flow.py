"""From submitted draft to finished revision: assessment, exercises, rewrite, reassessment.

Model calls run as background tasks after submission so the tablet can poll; a failure
leaves a retryable status ("assess_failed" / "reassess_failed") and a parent alert,
never a page stuck on "assessing". Names are redacted before text leaves the house.
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Awaitable, Callable

from wcoach import coach
from wcoach.assess import Assessment, AssessInvalid, build_request, consensus, validate
from wcoach.llm import LLMBadReply, LLMError, Provider, UsageGuard
from wcoach.redact import redact, restore_obj
from wcoach.report import same_text
from wcoach.rubric import CRITERIA
from wcoach.store import Store
from wcoach.writing import (MAX_CHARS, Closed, Conflict, NotAllowed, NotFound, WritingError,
                            WritingService, iso)

log = logging.getLogger(__name__)

Notify = Callable[[str], Awaitable[None]]


# The model sometimes breaks its own JSON; each extra try costs the child under a minute.
ASSESS_TRIES = 3


class TeacherBusy(WritingError):
    code = "teacher_busy"


@dataclass(frozen=True)
class FlowConfig:
    year_target: int
    redact_names: dict[str, str]
    assess_model: str
    coach_model: str
    assess_timeout_s: float = 180.0
    coach_timeout_s: float = 30.0
    assess_samples: int = 1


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
        self._tasks: set[asyncio.Task] = set()
        self._running: set[int] = set()

    # ---- background scheduling ----------------------------------------------------------

    def schedule_assessment(self, essay_id: int) -> None:
        if essay_id in self._running:
            return
        self._running.add(essay_id)
        task = asyncio.get_running_loop().create_task(self._run(essay_id))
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

    async def wait_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ---- model calls --------------------------------------------------------------------

    async def _call(self, system: str, user: str, model: str, timeout: float) -> dict:
        """The only path to the model: every outgoing field (essay, titles, quotes, earlier
        answers) is redacted here, and names are restored in the reply."""
        self.guard.charge()
        red, mapping = redact(user, self.cfg.redact_names)
        raw = await self.provider.complete_json(system, red, model=model, timeout=timeout)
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
        try:
            if version == "revision" and self._reuse_unchanged(e):
                self._set_status(essay_id, ok_status, None)
                return
            assessment = await self._assess(e, text)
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
                    db.execute("DELETE FROM exercises WHERE essay_id = ?", (essay_id,))
                    for seq, p in enumerate(assessment.priorities, start=1):
                        db.execute(
                            "INSERT INTO exercises(essay_id, seq, skill, kind, quote, why, "
                            "status) VALUES(?, ?, ?, ?, ?, ?, 'active')",
                            (essay_id, seq, p.skill, p.kind, p.quote,
                             json.dumps({"why": p.why, "goal": p.goal}, ensure_ascii=False)))
            if version == "draft":
                await self._open_all(essay_id)
            self._set_status(essay_id, ok_status, None)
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
            await self.notify(f"⚠️ 作文 #{essay_id}《{e['title']}》AI 点评失败：{reason}。"
                              "孩子的作文已保存，可在 iPad 上点“重试”。")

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
        system, user = build_request(e["genre"], self.cfg.year_target, e["title"],
                                     e["prompt"], text)
        last: Exception | None = None
        for _ in range(ASSESS_TRIES):  # ask again on a malformed reply
            try:
                raw = await self._call(system, user, self.cfg.assess_model,
                                       self.cfg.assess_timeout_s)
                return validate(raw, e["genre"], text)
            except (LLMBadReply, AssessInvalid) as exc:
                last = exc
        assert last is not None
        raise last

    async def _open_all(self, essay_id: int) -> None:
        ids = [r["id"] for r in self.store.all(
            "SELECT id FROM exercises WHERE essay_id = ? ORDER BY seq", (essay_id,))]
        results = await asyncio.gather(*(self.open_exercise(i) for i in ids),
                                       return_exceptions=True)
        for r in results:  # surface the first failure; successful openings are kept
            if isinstance(r, BaseException):
                raise r

    async def open_exercise(self, ex_id: int) -> dict:
        ex = self._exercise(ex_id)
        if ex["last_prompt"]:
            return json.loads(ex["last_prompt"])
        e = self.writing.essay(ex["essay_id"])
        user = coach.open_request(e["genre"], self.cfg.year_target, e["draft_text"],
                                  self._ex_payload(ex))
        last: Exception | None = None
        for _ in range(2):
            try:
                raw = await self._call(coach.coach_system(), user, self.cfg.coach_model,
                                       self.cfg.coach_timeout_s)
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
    def _ex_payload(ex: dict) -> dict:
        meta = json.loads(ex["why"])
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
            raise WritingError("attempt must be 1-1500 characters")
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
        opening = await self.open_exercise(ex_id)
        previous = [{"text": r["text"], "verdict": r["verdict"]} for r in self.store.all(
            "SELECT text, verdict FROM attempts WHERE exercise_id = ? ORDER BY n", (ex_id,))]
        user = coach.check_request(e["genre"], self.cfg.year_target, e["draft_text"],
                                   self._ex_payload(ex),
                                   coach.visible(opening, ex["kind"], ex["hint_level"]),
                                   ex["hint_level"], text, previous)
        try:
            raw = await self._call(coach.coach_system(), user, self.cfg.coach_model,
                                   self.cfg.coach_timeout_s)
            result = coach.parse_check(raw)
        except (LLMError, coach.CoachInvalid) as exc:
            log.warning("coach check failed for exercise %s: %s", ex_id, type(exc).__name__)
            raise TeacherBusy("the coach model did not answer") from exc
        new = coach.on_attempt(state, result["verdict"])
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
            db.execute("UPDATE exercises SET attempts = ?, status = ? WHERE id = ?",
                       (new.attempts, new.status, ex_id))
        self._maybe_finish_coaching(ex["essay_id"])
        return self.exercise_view(ex_id)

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
                           "COALESCE(revision_text, draft_text) WHERE id = ? AND "
                           "status = 'coaching'", (essay_id,))

    def exercise_view(self, ex_id: int) -> dict:
        ex = self._exercise(ex_id)
        opening = json.loads(ex["last_prompt"]) if ex["last_prompt"] else {}
        attempts = []
        for r in self.store.all("SELECT * FROM attempts WHERE exercise_id = ? ORDER BY n",
                                (ex_id,)):
            fb = json.loads(r["feedback"])
            attempts.append({"n": r["n"], "text": r["text"], "verdict": r["verdict"],
                             "feedback": fb["feedback"], "next_prompt": fb["next_prompt"]})
        return {"id": ex["id"], "seq": ex["seq"], "skill": ex["skill"], "kind": ex["kind"],
                "quote": ex["quote"], "status": ex["status"], "hint_level": ex["hint_level"],
                "attempts": ex["attempts"], "ready": bool(opening),
                "shown": coach.visible(opening, ex["kind"], ex["hint_level"]) if opening else
                None, "history": attempts}

    # ---- revision ---------------------------------------------------------------------

    def save_revision(self, essay_id: int, text: str, rev: int) -> int:
        if len(text) > MAX_CHARS:
            raise WritingError("text too long")
        with self.store.tx() as db:
            r = db.execute("SELECT status, revision_text, revision_rev FROM essays WHERE id = ?",
                           (essay_id,)).fetchone()
            if r is None:
                raise NotFound(f"essay {essay_id}")
            if r["status"] != "revising":
                raise Closed("not revising")
            if rev != r["revision_rev"]:
                raise Conflict(r["revision_text"] or "", r["revision_rev"])
            if text == r["revision_text"]:
                return r["revision_rev"]
            db.execute("UPDATE essays SET revision_text = ?, revision_rev = revision_rev + 1 "
                       "WHERE id = ?", (text, essay_id))
            return r["revision_rev"] + 1

    def submit_revision(self, essay_id: int, rev: int | None = None) -> bool:
        with self.store.tx() as db:
            r = db.execute("SELECT status, revision_text, revision_rev FROM essays WHERE id = ?",
                           (essay_id,)).fetchone()
            if r is None:
                raise NotFound(f"essay {essay_id}")
            if r["status"] != "revising":
                return False
            if rev is not None and rev != r["revision_rev"]:
                raise Conflict(r["revision_text"] or "", r["revision_rev"])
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
        if out["draft"] and out["revision"]:
            out["compare"] = compare(out["draft"], out["revision"])
        return out


def compare(first: dict, second: dict) -> dict:
    before = {c["id"]: c for c in first["criteria"]}
    rows = []
    for c in second["criteria"]:
        b = before.get(c["id"], {})
        rows.append({"id": c["id"], "label": c["label"], "max": c["max"],
                     "before": b.get("level"), "after": c["level"]})
    t1, t2 = first.get("total"), second.get("total")
    return {"criteria": rows, "before": t1, "after": t2}
