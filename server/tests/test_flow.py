import json
from datetime import date

import pytest

from wcoach.flow import Flow, FlowConfig, TeacherBusy
from wcoach.llm import LLMError, MockProvider, UsageGuard
from wcoach.rubric import CRITERIA
from wcoach.writing import Conflict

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


def smart_fallback(system: str, user: str) -> dict:
    payload = json.loads(user)
    if payload.get("mode") == "open":
        return OPEN
    if payload.get("mode") == "check":
        ok = "are" in payload["attempt"]
        return {"verdict": "correct" if ok else "try_again", "feedback": "fb",
                "next_prompt": "np"}
    return assessor_reply(payload["essay"], payload["genre"])


@pytest.fixture
def env(store, writing, clock):
    provider = MockProvider(fallback=smart_fallback)
    notes = Recorder()
    guard = UsageGuard(store, 100, lambda: date(2027, 2, 10))
    cfg = FlowConfig(year_target=5, redact_names={"Ali": "[CHILD]"},
                     assess_model="m-assess", coach_model="m-coach")
    flow = Flow(store, writing, provider, guard, cfg, notes, clock)
    return flow, provider, notes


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
    assert mech["kind"] == "mechanical" and mech["shown"]["example"] == "they are loyal"
    r = await flow.attempt(mech["id"], "Firstly, they are loyal.", 1)
    assert r["status"] == "done"
    await flow.attempt(think["id"], "dogs keep you fit", 1)
    flow.skip(think["id"])
    assert writing.essay(eid)["status"] == "revising"
    assert writing.essay(eid)["revision_text"] == ESSAY
    flow.save_revision(eid, ESSAY.replace("they is", "they are"), 0)
    assert flow.submit_revision(eid)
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
        flow.skip(ex["id"])
    flow.submit_revision(eid)
    provider.calls.clear()
    await flow.process(eid)
    assess_calls = [json.loads(u) for _, u, _ in provider.calls if "mode" not in json.loads(u)]
    assert len(assess_calls) == 1
    assert set(assess_calls[0]) == {"genre", "target_year", "task_title", "task_prompt",
                                    "criteria", "essay"}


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
    await flow.attempt(ex["id"], "dogs keep you fit", 1)
    with pytest.raises(Conflict):
        await flow.attempt(ex["id"], "another try", 1)
    again = await flow.attempt(ex["id"], "dogs keep you fit", 1)  # retried request
    assert again["attempts"] == 1


async def test_coach_outage_raises_teacher_busy_and_keeps_count(env, writing):
    flow, provider, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    ex = flow.child_view(eid)["exercises"][1]
    provider.queue(LLMError("down"))
    with pytest.raises(TeacherBusy):
        await flow.attempt(ex["id"], "try", 1)
    assert flow.exercise_view(ex["id"])["attempts"] == 0


async def test_daily_cap_stops_calls(env, writing, store, clock):
    flow, _, notes = env
    flow.guard = UsageGuard(store, 0, lambda: date(2027, 2, 10))
    eid = submitted_essay(writing)
    await flow.process(eid)
    assert writing.essay(eid)["status"] == "assess_failed"
