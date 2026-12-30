import pytest

from wcoach.coach import (CoachInvalid, ExerciseState, on_attempt, on_hint, on_skip,
                          parse_check, parse_open, visible)

OPENING = {"intro": "Nice!", "task": "Fix the other one.", "starter": "Firstly...",
           "example": "Then he drove home.", "hints": ["h1", "h2", "similar example"]}


def st(kind="thinking", status="active", hint=0, attempts=0):
    return ExerciseState(kind, status, hint, attempts)


def test_mechanical_exercise_shows_model_first():
    v = visible(OPENING, "mechanical", 0)
    assert v["example"] == "Then he drove home." and v["hints"] == []


def test_thinking_starts_with_starter_only():
    v = visible(OPENING, "thinking", 0)
    assert v["starter"] == "Firstly..." and v["example"] == "" and v["hints"] == []


def test_thinking_hint_ladder_caps_at_3():
    s = st()
    for _ in range(5):
        s = on_hint(s)
    assert s.hint_level == 3
    assert visible(OPENING, "thinking", 1)["hints"] == ["h1"]
    assert visible(OPENING, "thinking", 2)["hints"] == ["h1", "h2"]
    top = visible(OPENING, "thinking", 3)
    assert top["example"] == "similar example" and top["hints"] == ["h1", "h2"]


def test_seeing_example_does_not_finish_exercise():
    s = on_hint(on_hint(on_hint(st())))
    assert s.status == "active"


def test_correct_attempt_finishes():
    assert on_attempt(st(), "correct").status == "done"


def test_offer_skip_after_4_failed_attempts():
    s = st()
    for verdict in ("try_again", "partly_correct", "try_again"):
        s = on_attempt(s, verdict)
        assert s.status == "active"
    s = on_attempt(s, "try_again")
    assert s.status == "offer_skip" and s.attempts == 4
    assert on_attempt(s, "correct").status == "done"


def test_hint_comes_by_itself_only_after_misses():
    assert on_attempt(st(hint=1), "try_again", missed=1).hint_level == 2
    assert on_attempt(st(hint=1), "try_again").hint_level == 1
    assert on_attempt(st(hint=1), "partly_correct", missed=5).hint_level == 1
    assert on_attempt(st(hint=3), "try_again", missed=5).hint_level == 3


def test_finished_exercise_rejects_changes():
    for fn in (lambda s: on_attempt(s, "correct"), on_hint, on_skip):
        with pytest.raises(ValueError):
            fn(st(status="done"))
    with pytest.raises(ValueError):
        on_skip(st())  # skip is offered only after several tries
    assert on_skip(st(status="offer_skip")).status == "skipped"


def test_parse_open_requires_task_and_three_hints():
    assert parse_open(OPENING)["task"] == "Fix the other one."
    with pytest.raises(CoachInvalid):
        parse_open({**OPENING, "hints": ["only one"]})
    with pytest.raises(CoachInvalid):
        parse_open({**OPENING, "task": ""})


def test_parse_check_rejects_unknown_verdict():
    assert parse_check({"verdict": "correct", "feedback": "Yes!"})["verdict"] == "correct"
    with pytest.raises(CoachInvalid):
        parse_check({"verdict": "perfect", "feedback": "x"})
