import json
from datetime import date

import pytest

from wcoach import coach, scan
from wcoach.assess import build_request, consensus, validate
from wcoach.habits import HabitBook, is_a_an, split_out_a_an
from wcoach.moves import MASTER_AT, MOVES, clean_plan, ladder
from wcoach.rewards import (CAUGHT_MAX, FINISH, GOAL_KEPT, MOVE_MASTERED, MOVE_SHOWN, PLAN,
                            TROPHY, WARMUP, WEEK_DONE, WORD_LEARNED, card_prompt)
from wcoach.schedule import RECENT_DAYS
from wcoach.words import MASTER_DAYS, WordBook, card_word
from wcoach.writing import Closed, WritingError

from test_flow import ESSAY, assessor_reply, env, give_up, submitted_essay  # noqa: F401

FIRST, SECOND = (m.id for m in MOVES["persuasive"][:2])


# ---- writer's moves ---------------------------------------------------------------------

def test_only_the_move_being_practised_counts():
    state = ladder("persuasive", [(1, {SECOND}), (2, {FIRST}), (3, set()), (4, {FIRST})])
    assert state.active.id == FIRST and state.count == 2 and not state.mastered


def test_a_move_is_mastered_after_enough_drafts_and_the_next_one_starts():
    drafts = [(i, {FIRST, SECOND}) for i in range(1, MASTER_AT + 2)]
    state = ladder("persuasive", drafts)
    assert state.mastered == {FIRST: MASTER_AT}
    assert state.active.id == SECOND and state.count == 1


def test_a_move_needs_a_quote_from_the_essay():
    raw = assessor_reply(ESSAY, "persuasive")
    raw["moves"] = [{"id": FIRST, "shown": True, "quote": "because you walk them"},
                    {"id": SECOND, "shown": True, "quote": "words that are not there"}]
    got = {m.id: m for m in validate(raw, "persuasive", ESSAY).moves}
    assert got[FIRST].shown and got[FIRST].quote == "because you walk them"
    assert not got[SECOND].shown
    assert len(got) == len(MOVES["persuasive"])  # unmentioned moves are simply not shown


def test_markers_vote_on_each_move():
    def run(shown: bool):
        raw = assessor_reply(ESSAY, "persuasive")
        raw["moves"] = [{"id": FIRST, "shown": shown, "quote": "because you walk them"}]
        return validate(raw, "persuasive", ESSAY)
    assert consensus([run(True), run(True), run(False)]).moves[0].shown
    assert not consensus([run(True), run(False), run(False)]).moves[0].shown


def test_marker_is_told_the_focus_and_what_was_already_said():
    earlier = {"praised": ["clear signposts"], "worked_on": [{"skill": "explain_why", "times": 3}]}
    _, user = build_request("persuasive", 5, "t", "p", ESSAY, FIRST, earlier)
    payload = json.loads(user)
    assert payload["focus_move"] == FIRST and payload["earlier"] == earlier
    assert [m["id"] for m in payload["moves"]] == [m.id for m in MOVES["persuasive"]]


def test_plan_needs_one_answer_per_question():
    assert clean_plan("narrative", [" a  b ", "c", "d", "e"])[0] == "a b"
    with pytest.raises(ValueError):
        clean_plan("narrative", ["a", "b"])
    with pytest.raises(ValueError):
        clean_plan("narrative", ["a", "b", "c", 4])


# ---- coaching ---------------------------------------------------------------------------

def test_third_real_improvement_finishes_a_thinking_exercise():
    s = coach.ExerciseState("thinking", "active", 0, 0)
    s = coach.on_attempt(s, "partly_correct")
    s = coach.on_attempt(s, "try_again")
    assert s.status == "active"
    assert coach.on_attempt(s, "partly_correct").status == "done"
    m = coach.ExerciseState("mechanical", "active", 0, 2)
    assert coach.on_attempt(m, "partly_correct").status == "active"


# ---- a / an -----------------------------------------------------------------------------

def test_a_an_corrections_leave_small_words(store):
    assert is_a_an("a icy look", "an icy look") and is_a_an("An dog", "A dog")
    assert not is_a_an("on lunch", "at lunch") and not is_a_an("a apple", "an apple pie")
    store.exec("INSERT INTO essay_errors(essay_id, habit, quote, fix, start, end) VALUES"
               "(1, 'small_words', 'a owl', 'an owl', 0, 5),"
               "(1, 'small_words', 'on lunch', 'at lunch', 9, 17)")
    assert split_out_a_an(store) == 1 and split_out_a_an(store) == 0
    assert [r["habit"] for r in store.all("SELECT habit FROM essay_errors ORDER BY id")] == [
        "a_an", "small_words"]


# ---- catching slips alone ---------------------------------------------------------------

def err(quote: str, start: int) -> scan.Error:
    return scan.Error("spelling", quote, quote + "x", start, start + len(quote))


def test_caught_needs_the_words_gone_and_fewer_slips():
    after_text = "The gaint cat sat."
    before = [err("gaint", 4), err("catt", 10)]
    assert scan.caught(before, [err("gaint", 4)], after_text) == 1
    assert scan.caught(before, before, after_text) == 0       # reworded, scan finds as many
    assert scan.caught(before, [], "The gaint catt sat.") == 0  # scan wavered, text the same


# ---- word cards -------------------------------------------------------------------------

class Day:
    def __init__(self) -> None:
        self.d = date(2027, 2, 10)

    def __call__(self) -> date:
        return self.d

    def next(self) -> None:
        self.d = date.fromordinal(self.d.toordinal() + 1)


def misspell(store, *fixes: str, essay: int = 1) -> None:
    for f in fixes:
        store.exec("INSERT INTO essay_errors(essay_id, habit, quote, fix, start, end) "
                   "VALUES(?, 'spelling', 'x', ?, 0, 1)", (essay, f))


def test_only_single_words_become_cards():
    assert card_word("Giant.") == "giant" and card_word("don't") == "don't"
    assert card_word("in case") is None and card_word("an") is None


def test_a_word_is_learned_on_three_different_days(store):
    day = Day()
    book = WordBook(store, day)
    misspell(store, "giant", "giant", "field")
    assert book.warmup() == ["giant", "field"]
    for _ in range(MASTER_DAYS - 1):
        assert book.record([("giant", "Giant "), ("giant", "giant")])["learned"] == []
        assert "giant" not in book.warmup()  # once a day
        day.next()
    assert book.record([("giant", "giant"), ("nothere", "x")]) == {
        "results": [{"word": "giant", "ok": True}], "learned": ["giant"]}
    assert book.warmup() == ["field"]


def test_a_wrong_answer_or_a_new_misspelling_starts_the_word_over(store):
    day = Day()
    book = WordBook(store, day)
    misspell(store, "giant")
    book.record([("giant", "giant")])
    day.next()
    assert book.record([("giant", "gaint")])["results"] == [{"word": "giant", "ok": False}]
    assert book.cards()[0]["streak"] == 0
    for _ in range(MASTER_DAYS):
        day.next()
        book.record([("giant", "giant")])
    assert book.cards()[0]["mastered"]
    assert book.after_draft("A gaint cat.", ["giant"], {"giant"}) == []
    assert not book.cards()[0]["mastered"]


def test_spelling_a_card_word_right_in_a_draft_counts_as_a_day(store):
    day = Day()
    book = WordBook(store, day)
    misspell(store, "giant")
    for _ in range(MASTER_DAYS - 1):
        book.record([("giant", "giant")])
        day.next()
    assert book.after_draft("The Giant slept.", [], {"giant"}) == ["giant"]


# ---- stars ------------------------------------------------------------------------------

def stars(flow) -> dict[str, int]:
    return {r["kind"]: r["n"] for r in flow.store.all("SELECT kind, SUM(n) AS n FROM stars "
                                                      "GROUP BY kind")}


async def finish(flow, writing, eid: int) -> None:
    for ex in flow.child_view(eid)["exercises"]:
        await give_up(flow, ex["id"])
    flow.submit_revision(eid, writing.essay(eid)["revision_rev"])
    await flow.process(eid)


async def test_a_piece_pays_for_planning_finishing_and_never_twice(env, writing):
    flow, provider, _ = env
    provider.slips = []
    offer = writing.today()["offers"][0]
    e = writing.start(offer["id"])
    writing.save_plan(e["id"], ["a"] * 4)
    writing.save_draft(e["id"], ESSAY, 0)
    writing.submit(e["id"])
    await flow.process(e["id"])
    assert stars(flow) == {"plan": PLAN}
    await finish(flow, writing, e["id"])
    assert stars(flow) == {"plan": PLAN, "finish": FINISH}
    flow.rewards.essay(e["id"])
    flow.rewards.backfill()
    assert flow.rewards.total() == PLAN + FINISH
    assert [s["note"] for s in flow.child_view(e["id"])["stars"]][0] == "Planned before writing"
    with pytest.raises(Closed):
        writing.save_plan(e["id"], ["a"] * 4)


async def test_slips_caught_in_the_self_check_pay(env, writing, store):
    flow, provider, _ = env
    offer = writing.today()["offers"][0]
    e = writing.start(offer["id"])
    writing.save_draft(e["id"], ESSAY, 0)
    writing.open_self_check(e["id"])
    fixed = ESSAY.replace("they is loyal", "they are loyal")
    writing.save_draft(e["id"], fixed, 1)
    writing.submit(e["id"])

    async def scans(system, user, *, model, timeout, think=True, schema=None):
        p = json.loads(user)
        if p.get("mode") != "scan":
            return test_flow_fallback(system, user)
        has = "they is loyal" in p["essay"]
        return {"errors": [{"habit": "subject_verb_agreement", "quote": "they is loyal",
                            "fix": "they are loyal"}] if has else []}
    from test_flow import smart_fallback as test_flow_fallback
    provider.complete_json = scans
    await flow.process(e["id"])
    assert store.one("SELECT caught FROM self_checks")["caught"] == 1
    assert flow.child_view(e["id"])["caught"] == {"n": 1, "of": 1}
    assert stars(flow)["caught"] == 1 <= CAUGHT_MAX


async def test_no_self_check_change_means_nothing_caught_and_no_extra_scan(env, writing, store):
    flow, provider, _ = env
    offer = writing.today()["offers"][0]
    e = writing.start(offer["id"])
    writing.save_draft(e["id"], ESSAY, 0)
    writing.open_self_check(e["id"])
    writing.submit(e["id"])
    await flow.process(e["id"])
    assert store.one("SELECT caught FROM self_checks")["caught"] == 0
    assert sum(1 for _, u, _ in provider.calls if json.loads(u).get("mode") == "scan") == 1


async def test_showing_the_move_pays_and_the_thinking_exercise_follows_the_focus(env, writing,
                                                                                store, clock):
    flow, provider, _ = env
    provider.slips = []
    genre = writing.today()["offers"][0]["genre"]
    first = MOVES[genre][0].id

    def reply(shown: bool):
        def fallback(system, user):
            p = json.loads(user)
            if "mode" in p:
                from test_flow import smart_fallback
                return smart_fallback(system, user)
            assert p["focus_move"] == first
            raw = assessor_reply(p["essay"], p["genre"])
            raw["priorities"].append({"skill": first, "kind": "thinking",
                                      "quote": "Ali thinks dogs are great pets.",
                                      "why": "w", "goal": "g"})
            raw["moves"] = [{"id": first, "shown": shown, "quote": "because you walk them"}]
            return raw
        return fallback

    provider.fallback = reply(False)
    eid = submitted_essay(writing)
    await flow.process(eid)
    assert flow.child_view(eid)["exercises"][0]["skill"] == first
    assert "move" not in stars(flow)
    assert flow.moves.goal(genre)["count"] == 0

    store.exec("UPDATE essays SET status = 'done', genre = ? WHERE id = ?", (genre, eid))
    provider.fallback = reply(True)
    for k in range(MASTER_AT):
        clock.advance(days=7)
        store.exec("UPDATE essays SET status = 'done'")
        offer = next(o for o in writing.today()["offers"] if o["genre"] == genre)
        e = writing.start(offer["id"])
        writing.save_draft(e["id"], ESSAY, 0)
        writing.submit(e["id"])
        await flow.process(e["id"])
    got = stars(flow)
    assert got["move"] == MOVE_SHOWN * MASTER_AT and got["move_trophy"] == MOVE_MASTERED
    assert flow.moves.goal(genre)["id"] == MOVES[genre][1].id
    assert [t["kind"] for t in flow.rewards.trophies()] == ["move"]


async def test_keeping_a_goal_pays_and_retiring_it_wins_a_trophy(env, writing, store):
    flow, provider, _ = env
    sva = "subject_verb_agreement"
    for eid in (1, 2):  # two pieces with the slip put it on the watch list
        store.exec("INSERT INTO essays(id, topic_id, genre, title, prompt, local_date, "
                   "week_start, timer_min, started_at, deadline_at, status) VALUES"
                   "(?, 'x', 'persuasive', 't', 'p', '2027-01-01', '2026-12-28', 42, "
                   "'2027-01-01T00:00:00+00:00', '2027-01-01T01:00:00+00:00', 'done')", (eid,))
        store.exec("INSERT INTO error_scans VALUES(?, 100, 0, 'm', 's', 't')", (eid,))
        store.exec("INSERT INTO essay_errors(essay_id, habit, quote, fix, start, end) "
                   "VALUES(?, ?, 'q', 'f', 0, 1)", (eid, sva))
    for eid in (3, 4, 5):
        store.exec("INSERT INTO essays(id, topic_id, genre, title, prompt, local_date, "
                   "week_start, timer_min, started_at, deadline_at, status) VALUES"
                   "(?, 'x', 'persuasive', 't', 'p', '2027-01-01', '2026-12-28', 42, "
                   "'2027-01-01T00:00:00+00:00', '2027-01-01T01:00:00+00:00', 'coaching')",
                   (eid,))
        store.exec("INSERT INTO error_scans VALUES(?, 100, 0, 'm', 's', 't')", (eid,))
        flow.rewards.essay(eid)
    got = stars(flow)
    assert got["goal"] == 3 * GOAL_KEPT and got["trophy"] == TROPHY
    assert flow.rewards.trophies()[0]["kind"] == "habit"
    assert HabitBook(store).shown_habits("persuasive") == []


async def test_week_and_warmup_stars(env, writing, store):
    flow, _, _ = env
    writing.set_quota({"narrative": 1, "persuasive": 0, "information": 0})
    eid = submitted_essay(writing)
    await flow.process(eid)
    await finish(flow, writing, eid)
    assert stars(flow)["week"] == WEEK_DONE
    misspell(store, "giant", essay=99)
    flow.rewards.warmup(["giant"])
    flow.rewards.warmup([])
    got = stars(flow)
    assert got["warmup"] == WARMUP and got["word"] == WORD_LEARNED


async def test_reward_cards_go_to_the_parent_once_each(env, store):
    flow, _, notes = env
    flow.rewards.set_plan(10, "an ice cream")
    flow.rewards.give("test", 1, 9, "n")
    assert await flow.rewards.issue_cards() == 0 and flow.rewards.next_card_at() == 10
    flow.rewards.give("test", 2, 14, "n")
    assert await flow.rewards.issue_cards() == 2
    assert await flow.rewards.issue_cards() == 0
    assert len(notes.sent) == 2 and "an ice cream" in notes.sent[0]
    assert "“10 STARS”" in notes.sent[0] and "“20 STARS”" in notes.sent[1]
    assert flow.rewards.next_card_at() == 30
    summary = flow.rewards.summary()
    assert summary["stars"] == 23 and len(summary["cards"]) == 2
    flow.rewards.set_plan(0)
    flow.rewards.give("test", 3, 100, "n")
    assert await flow.rewards.issue_cards() == 0 and flow.rewards.next_card_at() is None
    with pytest.raises(ValueError):
        flow.rewards.set_plan(2)


async def test_a_card_whose_message_failed_is_sent_again(env):
    flow, _, notes = env
    flow.rewards.set_plan(10, "an ice cream")
    flow.rewards.give("test", 1, 12, "n")
    working = flow.rewards.notify

    async def down(text):
        return False

    flow.rewards.notify = down
    assert await flow.rewards.issue_cards() == 0 and flow.rewards.next_card_at() == 20
    flow.rewards.notify = working
    assert await flow.rewards.issue_cards() == 1 and len(notes.sent) == 1
    assert await flow.rewards.issue_cards() == 0


async def test_backfill_pays_what_a_finished_piece_is_still_owed(env, writing, store):
    flow, _, _ = env
    e = writing.start(writing.today()["offers"][0]["id"])
    writing.save_plan(e["id"], ["a"] * 4)
    writing.save_draft(e["id"], ESSAY, 0)
    writing.submit(e["id"])
    await flow.process(e["id"])
    await finish(flow, writing, e["id"])
    store.exec("DELETE FROM stars WHERE kind = 'finish'")
    flow.rewards.backfill()
    assert stars(flow) == {"plan": PLAN, "finish": FINISH}


async def test_restart_leaves_one_starter_star_and_old_pieces_unpaid(env, writing):
    flow, _, _ = env
    e = writing.start(writing.today()["offers"][0]["id"])
    writing.save_draft(e["id"], ESSAY, 0)
    writing.submit(e["id"])
    await flow.process(e["id"])
    await finish(flow, writing, e["id"])
    flow.rewards.set_plan(5)
    flow.rewards.give("test", 1, 9, "n")
    await flow.rewards.issue_cards()
    flow.rewards.restart()
    flow.rewards.backfill()
    assert stars(flow) == {"starter": 1} and flow.rewards.next_card_at() == 5


def test_card_prompt_names_the_treat_and_nothing_personal():
    text = card_prompt(3, 150, "1 hour of TV", ["spelling", "capital letters"])
    assert "150 STARS" in text and "1 hour of TV" in text and "card #3" in text
    assert "spelling, capital letters" in text


# ---- rewriting an old topic -------------------------------------------------------------

async def test_an_old_topic_comes_back_marked_and_shows_the_earlier_piece(env, writing, store,
                                                                         clock):
    flow, _, _ = env
    eid = submitted_essay(writing)
    await flow.process(eid)
    await finish(flow, writing, eid)
    topic = writing.essay(eid)["topic_id"]
    first_day = writing.essay(eid)["local_date"]
    store.exec("UPDATE topics SET active = 0 WHERE id != ?", (topic,))
    clock.advance(days=RECENT_DAYS + 1)
    offers = writing.today()["offers"]
    assert [(o["id"], o["written_before"]) for o in offers] == [(topic, first_day)]
    again = submitted_essay(writing, ESSAY + " Dogs are fun.")
    await flow.process(again)
    assert "previous" not in flow.child_view(again)
    await finish(flow, writing, again)
    assert flow.child_view(again)["previous"]["local_date"] == first_day
    assert "previous" not in flow.child_view(eid)


def test_plan_is_refused_for_a_bad_shape(writing):
    e = writing.start(writing.today()["offers"][0]["id"])
    with pytest.raises(WritingError):
        writing.save_plan(e["id"], ["only one"])
    assert writing.plan_view(e["id"], e["genre"])["answers"] is None
    writing.save_plan(e["id"], ["a", "b", "c", "d"])
    assert writing.plan_view(e["id"], e["genre"])["answers"] == ["a", "b", "c", "d"]


def test_tablet_endpoints_for_plan_warmup_progress_and_notes(env, writing, store):
    from starlette.testclient import TestClient
    from wcoach.auth import Auth
    from wcoach.http import build_app

    flow, _, _ = env
    auth = Auth(store, frozenset({"testclient"}))
    client = TestClient(build_app(auth, writing, flow, web_dir=None, clock=flow.clock))
    page = client.get(f"/pair?code={auth.new_pair_code(flow.clock())}")
    client.headers["Authorization"] = "Bearer " + page.text.split('"wc_token", "')[1].split('"')[0]
    misspell(store, "wonderful")
    store.exec("INSERT INTO reader_notes(essay_id, quote, comment, created_at) "
               "VALUES(NULL, 'q', 'c', '2026-01-01T00:00:00+00:00')")

    today = client.get("/api/today").json()
    assert today["stars"] == 0 and today["warmup"] and len(today["notes"]) == 1
    assert "goal" in today["offers"][0]
    e = client.post("/api/essays", json={"topic_id": today["offers"][0]["id"]}).json()
    assert client.put(f"/api/essays/{e['id']}/plan", json={"fields": ["a"]}).status_code == 422
    assert client.put(f"/api/essays/{e['id']}/plan",
                      json={"fields": ["a b"] * 4}).json()["answers"] == ["a b"] * 4
    assert client.post("/api/warmup", json={"answers": "x"}).status_code == 422
    done = client.post("/api/warmup", json={"answers": [{"word": "wonderful",
                                                         "typed": "wonderful"}]}).json()
    assert done["stars"] == WARMUP
    assert client.post(f"/api/notes/{today['notes'][0]['id']}/seen").json() == {"ok": True}
    assert client.get("/api/today").json()["notes"] == []
    assert client.get("/api/progress").json()["stars"] == WARMUP
