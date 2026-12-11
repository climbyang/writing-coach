from datetime import timedelta

import pytest

from wcoach.writing import Closed, Conflict, NotAllowed, parse


def start_first(writing):
    offer = writing.today()["offers"][0]
    return writing.start(offer["id"])


def test_offers_stable_across_refresh(writing):
    a = [o["id"] for o in writing.today()["offers"]]
    b = [o["id"] for o in writing.today()["offers"]]
    assert a == b and len(a) == 3


def test_start_records_server_deadline(writing, clock):
    e = start_first(writing)
    assert e["status"] == "writing"
    assert parse(e["deadline_at"]) - parse(e["started_at"]) == timedelta(minutes=42)
    assert parse(e["started_at"]) == clock.now


def test_start_twice_returns_same_essay(writing):
    e = start_first(writing)
    assert writing.start(e["topic_id"])["id"] == e["id"]


def test_start_rejects_topic_not_offered(writing):
    offered = {o["id"] for o in writing.today()["offers"]}
    other = next(t for t in ("n-0", "n-1", "n-2", "p-0", "p-1", "p-2", "i-0", "i-1", "i-2")
                 if t not in offered)
    with pytest.raises(NotAllowed):
        writing.start(other)


def test_save_increments_revision(writing):
    e = start_first(writing)
    assert writing.save_draft(e["id"], "Hello", 0) == 1
    assert writing.save_draft(e["id"], "Hello there", 1) == 2
    assert writing.save_draft(e["id"], "Hello there", 2) == 2  # unchanged text


def test_stale_revision_rejected_returns_server_copy(writing):
    e = start_first(writing)
    writing.save_draft(e["id"], "newer text", 0)
    with pytest.raises(Conflict) as exc:
        writing.save_draft(e["id"], "older text", 0)
    assert exc.value.server_text == "newer text" and exc.value.server_rev == 1
    assert writing.essay(e["id"])["draft_text"] == "newer text"


def test_save_within_grace_accepted(writing, clock):
    e = start_first(writing)
    clock.advance(minutes=42, seconds=5)
    assert writing.save_draft(e["id"], "last words", 0) == 1


def test_save_after_grace_rejected(writing, clock):
    e = start_first(writing)
    clock.advance(minutes=42, seconds=11)
    with pytest.raises(Closed):
        writing.save_draft(e["id"], "too late", 0)


def test_autosubmit_after_deadline_uses_last_saved(writing, clock):
    e = start_first(writing)
    writing.save_draft(e["id"], "my essay so far", 0)
    clock.advance(minutes=30)
    assert writing.autosubmit_due() == []
    clock.advance(minutes=13)
    assert writing.autosubmit_due() == [e["id"]]
    after = writing.essay(e["id"])
    assert after["status"] == "assessing" and after["submit_kind"] == "timeout"
    assert after["draft_text"] == "my essay so far"
    assert writing.autosubmit_due() == []


def test_submit_is_idempotent(writing):
    e = start_first(writing)
    assert writing.submit(e["id"]) is True
    assert writing.submit(e["id"]) is False
    with pytest.raises(Closed):
        writing.save_draft(e["id"], "after submit", 0)


def test_today_mode_transitions(writing, store, clock):
    assert writing.today()["mode"] == "offers"
    e = start_first(writing)
    assert writing.today()["mode"] == "writing"
    writing.submit(e["id"])
    assert writing.today() ["mode"] == "assessing"
    store.exec("UPDATE essays SET status = 'done' WHERE id = ?", (e["id"],))
    assert writing.today()["mode"] == "done_today"
    clock.advance(days=1)
    assert writing.today()["mode"] == "offers"


def test_week_done_when_quota_met(writing, store):
    writing.set_quota({"narrative": 1, "information": 0, "persuasive": 0})
    e = start_first(writing)
    assert e["genre"] == "narrative"
    store.exec("UPDATE essays SET status = 'done' WHERE id = ?", (e["id"],))
    assert writing.today()["mode"] == "week_done"


def test_assigned_topic_replaces_offers_once(writing, store):
    t = writing.assign_topic("persuasive", "Pets at school", "Should pets be allowed?")
    offers = writing.today()["offers"]
    assert [o["id"] for o in offers] == [t.id]
    e = writing.start(t.id)
    store.exec("UPDATE essays SET status = 'done' WHERE id = ?", (e["id"],))
    writing.set_daily_max(2)
    assert t.id not in [o["id"] for o in writing.today()["offers"]]


def test_minute_records_are_idempotent(writing, store):
    e = start_first(writing)
    writing.record_minute(e["id"], "draft", 3, 40, 0, 0)
    writing.record_minute(e["id"], "draft", 3, 45, 1, 120)
    rows = store.all("SELECT * FROM essay_minutes")
    assert len(rows) == 1 and rows[0]["words"] == 45 and rows[0]["paste_chars"] == 120


def test_submit_with_stale_rev_conflicts(writing):
    e = writing.start(writing.today()["offers"][0]["id"])
    writing.save_draft(e["id"], "first", 0)
    with pytest.raises(Conflict):
        writing.submit(e["id"], rev=0)
    assert writing.submit(e["id"], rev=1)


def test_late_manual_submit_recorded_as_timeout(writing, clock):
    e = writing.start(writing.today()["offers"][0]["id"])
    clock.advance(minutes=60)
    assert writing.submit(e["id"], "manual")
    assert writing.essay(e["id"])["submit_kind"] == "timeout"
