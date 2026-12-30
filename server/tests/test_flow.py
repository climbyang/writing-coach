import json
from dataclasses import replace
from datetime import date

import pytest

from wcoach import plan
from wcoach.flow import ASSESS_TRIES, Flow, FlowConfig, LostText, TeacherBusy, Unchanged
from wcoach.llm import LLMBadReply, LLMError, MockProvider, UsageGuard
from wcoach.rubric import CRITERIA
from wcoach.writing import Conflict, NotAllowed

ESSAY = ("Ali thinks dogs are great pets. Firstly, they is loyal. "
         "Secondly, dogs keep you fit because you walk them.")


def assessor_reply(essay: str, genre: str) -> dict:
    first = essay.split(".")[0] + "."
    return {
        "criteria": [{"id": c.id, "level": 1, "evidence": [{"quote": first}], "reason": "r"}
                     for c in CRITERIA[genre]],
        "strengths": [{"quote": first, "comment": "clear"}],
        "priorities": [
            {"skill": "subject_verb_agreement", "kind": "mechanical", "quote": "they is loyal",
             "why": "w", "goal": "g"},
            {"skill": "explaining_why", "kind": "thinking",
             "quote": "dogs keep you fit", "why": "w", "goal": "g"}],
        "fact_flags": [], "summary": "Good start.", "parent_summary": "不错",
    }


OPEN = {"intro": "Nice", "task": "Do it", "starter": "Dogs...", "example": "they are loyal",
        "hints": ["a", "b", "c"]}


class Recorder:
    def __init__(self):
        self.sent: list[str] = []

    async def __call__(self, text: str) -> None:
        self.sent.append(text)


SLIP = {"habit": "subject_verb_agreement", "quote": "they is loyal", "fix": "they are loyal"}
MECH = "Firstly, they is loyal."
THINK = "Secondly, dogs keep you fit because you walk them."


class ScanAside(MockProvider):
    """Answers error scans from .slips, so queued replies go to marking and coaching."""
    slips: object = [SLIP]

    async def complete_json(self, system, user, *, model, timeout, think=True, schema=None):
        if json.loads(user).get("mode") != "scan":
            return await super().complete_json(system, user, model=model, timeout=timeout)
        self.calls.append((system, user, model))
        if isinstance(self.slips, Exception):
            raise self.slips
        return {"errors": self.slips}


def smart_fallback(system: str, user: str) -> dict:
    payload = json.loads(user)
    if payload.get("mode") == "open":
        return OPEN
    if payload.get("mode") == "check":
        ok = " are " in payload["attempt"]
        return {"verdict": "correct" if ok else "try_again", "feedback": "fb",
                "next_prompt": "np"}
    return assessor_reply(payload["essay"], payload["genre"])


@pytest.fixture
def env(store, writing, clock):
    provider = ScanAside(fallback=smart_fallback)
    notes = Recorder()
    guard = UsageGuard(store, 100, lambda: date(2027, 2, 10))
    cfg = FlowConfig(year_target=5, redact_names={"Ali": "[CHILD]"},
                     assess_model="m-assess", coach_model="m-coach")
    flow = Flow(store, writing, provider, guard, cfg, notes, clock)
    return flow, provider, notes


async def give_up(flow, ex_id: int) -> None:
    """Four wrong answers unlock skip; then skip."""
    for n in range(1, 5):
        passage = flow.exercise_view(ex_id)["passage"]
        await flow.attempt(ex_id, f"{passage} Try {n}.", n)
    flow.skip(ex_id)


def submitted_essay(writing, text=ESSAY):
    offer = writing.today()["offers"][0]
    e = writing.start(offer["id"])
    writing.save_draft(e["id"], text, 0)
    writing.submit(e["id"])
    return e["id"]


async def test_flow_end_to_end_with_mock(env, writing):
    flow, provider, notes = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    view = flow.child_view(eid)
    assert view["essay"]["status"] == "coaching"
    assert "parent_summary" not in view["draft"]
    # the real name never reached the model
    assert all("Ali" not in user for _, user, _ in provider.calls)
    mech, think = view["exercises"]
    assert mech["passage"] == MECH and think["passage"] == THINK
    assert "they are" not in json.dumps(mech)  # the answer is never sent to the tablet
    r = await flow.attempt(mech["id"], "Firstly, they are very loyal.", 1)
    assert r["status"] == "done"
    fixed = ESSAY.replace("they is loyal", "they are very loyal")
    assert writing.essay(eid)["revision_text"] == fixed
    assert writing.essay(eid)["draft_text"] == ESSAY
    assert flow.exercise_view(think["id"])["passage"] == THINK  # moved along with the text
    await give_up(flow, think["id"])
    e = writing.essay(eid)
    assert e["status"] == "revising" and e["revision_text"] == fixed
    assert flow.child_view(eid)["left"] == []
    assert flow.submit_revision(eid, e["revision_rev"])
    await flow.process(eid)
    final = flow.child_view(eid)
    assert final["essay"]["status"] == "done"
    assert final["compare"]["criteria"][0]["before"] == 1
    assert notes.sent == []


async def test_reassess_request_omits_first_scores(env, writing):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    for ex in flow.child_view(eid)["exercises"]:
        await give_up(flow, ex["id"])
    flow.save_revision(eid, ESSAY + " They are fun too.", 0)
    flow.submit_revision(eid)
    provider.calls.clear()
    await flow.process(eid)
    assess_calls = [json.loads(u) for _, u, _ in provider.calls if "mode" not in json.loads(u)]
    assert len(assess_calls) == 1
    assert set(assess_calls[0]) == {"genre", "target_year", "task_title", "task_prompt",
                                    "criteria", "moves", "focus_move", "earlier", "essay"}


async def test_assess_failure_sets_retryable_state(env, writing):
    flow, provider, notes = env
    eid = submitted_essay(writing)
    provider.queue(LLMError("timeout"))
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "assess_failed"
    assert len(notes.sent) == 1 and str(eid) in notes.sent[0]
    assert writing.today()["mode"] == "assess_failed"
    assert flow.retry(eid)
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "coaching"


async def test_invalid_reply_retried_once(env, writing):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    provider.queue({"criteria": []})  # structurally invalid, then fallback is valid
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "coaching"


async def test_attempt_number_conflict_409(env, writing):
    flow, _, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    ex = flow.child_view(eid)["exercises"][1]
    await flow.attempt(ex["id"], THINK + " Yes.", 1)
    with pytest.raises(Conflict):
        await flow.attempt(ex["id"], THINK + " Another try.", 1)
    again = await flow.attempt(ex["id"], THINK + " Yes.", 1)  # retried request
    assert again["attempts"] == 1


async def test_coach_outage_raises_teacher_busy_and_keeps_count(env, writing):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    ex = flow.child_view(eid)["exercises"][1]
    provider.queue(LLMError("down"))
    with pytest.raises(TeacherBusy):
        await flow.attempt(ex["id"], THINK + " Yes.", 1)
    assert flow.exercise_view(ex["id"])["attempts"] == 0


async def test_daily_cap_stops_calls(env, writing, store, clock):
    flow, _, notes = env
    flow.guard = UsageGuard(store, 0, lambda: date(2027, 2, 10))
    eid = submitted_essay(writing)
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "assess_failed"


async def test_every_model_field_is_redacted(env, writing):
    flow, provider, _ = env
    writing.assign_topic("persuasive", "Why Ali loves dogs", "Ali, tell us why.")
    eid = submitted_essay(writing)
    await flow.process(eid)
    mech = flow.child_view(eid)["exercises"][0]
    await flow.attempt(mech["id"], "Ali wrote it wrong", 1)       # earlier answer with the name
    await flow.attempt(mech["id"], "Ali says they are loyal", 2)  # history is resent here
    assert provider.calls and all("Ali" not in user for _, user, _ in provider.calls)
    # names come back in what the child sees
    assert flow.exercise_view(mech["id"])["history"][1]["text"] == "Ali says they are loyal"


async def test_unexpected_model_error_still_retryable(env, writing):
    flow, provider, notes = env
    eid = submitted_essay(writing)
    provider.queue(RuntimeError("boom"))
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "assess_failed"
    assert len(notes.sent) == 1


async def test_wrong_typed_lists_do_not_crash(env, writing):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    reply = assessor_reply(ESSAY, writing.essay(eid)["genre"])
    provider.queue({**reply, "strengths": {"quote": "x"}, "fact_flags": 3})
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "coaching"


async def test_skip_during_check_is_not_overwritten(env, writing, store):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    ex = flow.child_view(eid)["exercises"][1]
    store.exec("UPDATE exercises SET status = 'offer_skip', attempts = 4 WHERE id = ?",
               (ex["id"],))

    def skip_while_checking(system, user):
        flow.skip(ex["id"])  # the child taps skip while the model is still thinking
        return {"verdict": "try_again", "feedback": "f", "next_prompt": "n"}

    provider.fallback, old = skip_while_checking, provider.fallback
    with pytest.raises(NotAllowed):
        await flow.attempt(ex["id"], THINK + " Late.", 5)
    provider.fallback = old
    assert flow.exercise_view(ex["id"])["status"] == "skipped"


async def test_skip_before_offer_is_refused(env, writing):
    flow, _, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    with pytest.raises(NotAllowed):
        flow.skip(flow.child_view(eid)["exercises"][0]["id"])


async def test_revision_submit_checks_rev(env, writing):
    flow, _, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    for ex in flow.child_view(eid)["exercises"]:
        await give_up(flow, ex["id"])
    flow.save_revision(eid, ESSAY + " Newer text from another tab.", 0)
    with pytest.raises(Conflict):
        flow.submit_revision(eid, rev=0)
    assert flow.submit_revision(eid, rev=1)


async def test_revision_with_most_text_gone_is_not_handed_in(env, writing):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    mech, think = flow.child_view(eid)["exercises"]
    await flow.attempt(mech["id"], "Firstly, they are loyal.", 1)
    await give_up(flow, think["id"])
    e = writing.essay(eid)
    fixed = e["revision_text"]
    assert "they are loyal" in fixed and e["revision_kept"] == fixed

    provider.calls.clear()
    for lost in (" ", "", "Ali thinks dogs are great pets."):
        rev = flow.save_revision(eid, lost, writing.essay(eid)["revision_rev"])
        with pytest.raises(LostText):
            flow.submit_revision(eid, rev)
    e = writing.essay(eid)
    assert e["status"] == "revising" and e["revision_kept"] == fixed and provider.calls == []

    assert flow.submit_revision(eid, flow.save_revision(eid, fixed, e["revision_rev"]))
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "done"


async def test_words_added_while_revising_are_kept_too(env, writing):
    flow, _, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    for ex in flow.child_view(eid)["exercises"]:
        await give_up(flow, ex["id"])
    longer = writing.essay(eid)["revision_text"] + " They also guard the house at night."
    rev = flow.save_revision(eid, longer, writing.essay(eid)["revision_rev"])
    flow.save_revision(eid, " ", rev)
    assert writing.essay(eid)["revision_kept"] == longer


async def test_blank_draft_can_still_finish_its_revision(env, writing, store):
    flow, _, _ = env
    eid = submitted_essay(writing)
    store.exec("UPDATE essays SET status = 'revising', draft_text = '', revision_text = '' "
               "WHERE id = ?", (eid,))
    assert flow.submit_revision(eid)


async def test_bad_reply_is_retried_once(env, writing):
    flow, provider, notes = env
    eid = submitted_essay(writing)
    provider.queue(LLMBadReply("reply hit the token limit"))
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "coaching"
    assert notes.sent == []


async def test_bad_exercise_opening_is_retried_once(env, writing):
    flow, provider, notes = env
    eid = submitted_essay(writing)
    provider.queue(assessor_reply(ESSAY, writing.essay(eid)["genre"]),
                   LLMBadReply("reply is not JSON"))
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "coaching"
    assert notes.sent == []


async def test_repeated_bad_reply_fails_and_logs_the_reason(env, writing, caplog):
    flow, provider, notes = env
    eid = submitted_essay(writing)
    provider.queue(*[LLMBadReply("reply hit the token limit")] * ASSESS_TRIES)
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "assess_failed"
    assert "reply hit the token limit" in caplog.text
    assert len(notes.sent) == 1


def marked(genre: str, level: int, summary: str) -> dict:
    reply = assessor_reply(ESSAY, genre)
    for c in reply["criteria"]:
        c["level"] = level
    return {**reply, "summary": summary}


async def test_three_markings_keep_the_median(env, writing):
    flow, provider, _ = env
    flow.cfg = replace(flow.cfg, assess_samples=3)
    eid = submitted_essay(writing)
    genre = writing.essay(eid)["genre"]
    provider.queue(marked(genre, 0, "low"), marked(genre, 2, "high"), marked(genre, 1, "mid"))
    await flow.process(eid)
    a = flow.assessment(eid, "draft")
    n = len(CRITERIA[genre])
    assert a["total"]["score"] == n and a["samples"] == [0, n, 2 * n]
    assert a["summary"] == "mid"
    assert "samples" not in flow.child_view(eid)["draft"]


async def test_one_failed_marking_does_not_block_the_child(env, writing):
    flow, provider, notes = env
    flow.cfg = replace(flow.cfg, assess_samples=3)
    eid = submitted_essay(writing)
    provider.queue(LLMError("timeout"))
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "coaching" and notes.sent == []
    assert len(flow.assessment(eid, "draft")["samples"]) == 2


async def test_unchanged_revision_is_not_marked_again(env, writing):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    for ex in flow.child_view(eid)["exercises"]:
        await give_up(flow, ex["id"])
    flow.submit_revision(eid)
    provider.calls.clear()
    await flow.process(eid)
    assert provider.calls == [] and writing.essay(eid)["status"] == "done"
    assert flow.assessment(eid, "revision") == flow.assessment(eid, "draft")


async def test_attempt_must_change_the_passage_and_keep_it(env, writing):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    mech = flow.child_view(eid)["exercises"][0]
    provider.calls.clear()
    with pytest.raises(Unchanged):
        await flow.attempt(mech["id"], MECH + " ", 1)
    with pytest.raises(LostText):
        await flow.attempt(mech["id"], "are", 1)
    assert provider.calls == [] and flow.exercise_view(mech["id"])["attempts"] == 0
    for _ in range(3):
        flow.hint(mech["id"])
    r = await flow.attempt(mech["id"], MECH, 1)  # the scan may be wrong: allowed after hints
    assert r["attempts"] == 1


async def test_rejected_attempt_does_not_touch_the_text(env, writing):
    flow, _, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    mech = flow.child_view(eid)["exercises"][0]
    r = await flow.attempt(mech["id"], "Firstly, they is so loyal.", 1)
    assert r["history"][0]["verdict"] == "try_again" and r["passage"] == MECH
    assert writing.essay(eid)["revision_text"] == ESSAY


def partly(system: str, user: str) -> dict:
    return {"verdict": "partly_correct", "feedback": "fb", "next_prompt": "np"}


@pytest.mark.parametrize("rescan, quote", [
    ([{**SLIP, "quote": "dogs is always", "fix": "dogs are always"}], "dogs is always"),
    ([], "Firstly, dogs is always loyal."),              # nothing found: same place, new words
    (LLMError("down"), "Firstly, dogs is always loyal."),
])
async def test_a_reworded_slip_is_not_forgotten(env, writing, rescan, quote):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    mech = flow.child_view(eid)["exercises"][0]
    provider.fallback, provider.slips = partly, rescan
    await flow.attempt(mech["id"], "Firstly, dogs is always loyal.", 1)
    provider.calls.clear()
    r = await flow.attempt(mech["id"], "Firstly, dogs is always so loyal.", 2)
    sent = [json.loads(u) for _, u, _ in provider.calls if json.loads(u)["mode"] == "check"]
    assert [s["quote"] for s in sent[0]["slips"]] == [quote]
    for _ in range(3):
        r = flow.hint(mech["id"])
    assert len(r["shown"]["hints"]) == 3 and "1 place" in r["shown"]["task"]


async def test_feedback_and_list_name_the_same_number(env, writing):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    mech = flow.child_view(eid)["exercises"][0]
    provider.fallback = partly
    provider.slips = [{**SLIP, "quote": "dogs is loyal", "fix": "dogs are loyal"},
                      {**SLIP, "quote": "cats is not", "fix": "cats are not"}]
    r = await flow.attempt(mech["id"], "Firstly, dogs is loyal, cats is not.", 1)
    assert "2 places" in r["shown"]["task"] and "2 places" in r["history"][-1]["feedback"]


async def test_everything_fixed_finishes_even_if_the_coach_wavers(env, writing):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    mech = flow.child_view(eid)["exercises"][0]
    provider.fallback, provider.slips = partly, LLMError("down")
    r = await flow.attempt(mech["id"], "Firstly, they are loyal friends.", 1)
    assert r["status"] == "active"  # no second opinion, so the coach's word stands
    provider.slips = []
    r = await flow.attempt(mech["id"], "Firstly, they are loyal good friends.", 2)
    assert r["status"] == "done" and r["history"][-1]["feedback"] == plan.ALL_FIXED


async def test_two_misses_in_a_row_bring_the_next_hint(env, writing):
    flow, _, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    mech = flow.child_view(eid)["exercises"][0]
    levels = []
    for n in range(1, 7):
        r = await flow.attempt(mech["id"], f"Firstly, they is loyal {n}.", n)
        levels.append(r["hint_level"])
    assert levels == [0, 1, 1, 2, 2, 3]


async def test_blank_piece_is_closed_and_does_not_block_the_next(env, writing, clock):
    flow, provider, notes = env
    e = writing.start(writing.today()["offers"][0]["id"])
    clock.advance(minutes=43)
    for eid in writing.autosubmit_due():
        await flow.process(eid)
    assert writing.essay(e["id"])["status"] == "blank" and provider.calls == []
    assert len(notes.sent) == 1 and e["title"] in notes.sent[0]
    state = writing.today()
    assert state["mode"] == "offers" and state["week"]["written_today"] == 0
    assert state["week"]["done"] == []
    assert not flow.retry(e["id"])
    assert all(o["written_before"] is None for o in state["offers"])
    writing.start(state["offers"][0]["id"])


async def test_failure_notice_says_what_to_do(env, writing):
    flow, provider, notes = env
    eid = submitted_essay(writing)
    provider.queue(LLMError("HTTP 402"))
    await flow.process(eid)
    assert "余额" in notes.sent[0] and "充值" in notes.sent[0]


async def test_failed_scan_falls_back_to_the_markers_priorities(env, writing):
    flow, provider, notes = env
    provider.slips = LLMError("down")
    eid = submitted_essay(writing)
    await flow.process(eid)
    mech, think = flow.child_view(eid)["exercises"]
    assert mech["passage"] == MECH and think["passage"] == THINK and notes.sent == []
    assert flow.habits.pieces() == []       # not measured, rather than "no errors"
    provider.slips = [SLIP]
    flow.resume_pending()                   # picked up after the next restart
    await flow.wait_idle()
    assert flow.habits.pieces()[0].counts == {"subject_verb_agreement": 1}


async def test_watch_list_reaches_the_next_piece(env, writing, store):
    flow, _, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    for old in (-3, -2):
        store.exec("INSERT INTO error_scans VALUES(?, 100, 0, 'm', 'v', 't')", (old,))
        store.exec("INSERT INTO essay_errors(essay_id, habit, quote, fix, start, end) "
                   "VALUES(?, 'spelling', 'musle', 'muscle', 0, 5)", (old,))
        store.exec("INSERT INTO essay_errors(essay_id, habit, quote, fix, start, end) "
                   "VALUES(?, 'spelling', 'averge', 'average', 9, 15)", (old,))
    store.exec("UPDATE essay_errors SET fix = 'Average' WHERE fix = 'average' AND essay_id = -2")
    [item] = flow.child_view(eid)["checklist"]
    assert item["habit"] == "spelling" and set(item["words"]) == {"muscle", "Average"}
