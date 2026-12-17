from wcoach.habits import HABITS, Piece, habit_for_skill, profile
from wcoach.report import habit_lines, habits_overview, self_check_line

SVA = "subject_verb_agreement"


def pieces(*counts, habit=SVA, words=100, speech=False):
    return [Piece(i, words, speech, {habit: n} if n else {}) for i, n in enumerate(counts, 1)]


def watched(ps):
    return {w.habit: w.streak for w in profile(ps).watching}


def test_one_slip_is_not_a_habit_but_two_of_three_is():
    assert watched(pieces(2)) == {}
    assert watched(pieces(2, 0, 0, 1)) == {}
    assert watched(pieces(2, 0, 1)) == {SVA: 0}


def test_three_clean_pieces_in_a_row_retire_a_habit():
    assert watched(pieces(1, 1, 0, 0)) == {SVA: 2}
    assert watched(pieces(1, 1, 0, 0, 1)) == {SVA: 0}  # a relapse starts the count again
    p = profile(pieces(1, 1, 0, 0, 0))
    assert p.watching == [] and p.retired == {SVA: 5}


def test_retired_habit_can_come_back():
    assert watched(pieces(1, 1, 0, 0, 0, 1)) == {}
    assert watched(pieces(1, 1, 0, 0, 0, 1, 1)) == {SVA: 0}


def test_pieces_without_dialogue_do_not_count_for_speech():
    h = "speech_punctuation"
    ps = pieces(2, 2, habit=h, speech=True) + [Piece(i, 100, False, {}) for i in (3, 4, 5)]
    assert watched(ps) == {h: 0}


def test_spelling_is_judged_by_rate():
    assert watched(pieces(4, 4, 2, habit="spelling", words=200)) == {"spelling": 1}


def test_shows_three_and_keeps_the_oldest_goals():
    old = {"spelling": 5, SVA: 1, "tense": 2}
    ps = [Piece(1, 100, False, old), Piece(2, 100, False, old),
          Piece(3, 100, False, {**old, "capitals": 9}), Piece(4, 100, False, {**old, "capitals": 9})]
    p = profile(ps)
    assert [w.habit for w in p.shown("persuasive")] == ["spelling", "tense", SVA]
    assert len(p.watching) == 4


def test_goals_fit_the_genre_and_broad_habits_wait():
    seen = {"speech_punctuation": 9, "small_words": 8, "tense": 2, SVA: 1, "spelling": 5}
    p = profile([Piece(i, 100, True, seen) for i in (1, 2)])
    assert [w.habit for w in p.shown("narrative")] == ["speech_punctuation", "spelling", "tense"]
    assert [w.habit for w in p.shown("persuasive")] == ["spelling", "tense", SVA]


def test_marker_skills_map_to_habits():
    assert habit_for_skill("spelling_homophones") == "homophones"
    assert habit_for_skill("subject_verb_agreement") == SVA
    assert habit_for_skill("explaining_why") is None
    assert all(h.wrong != h.right for h in HABITS.values())


def test_report_lines_follow_a_habit_across_pieces():
    ps = pieces(3, 1, 0, 0, 0)
    assert habit_lines(ps[:1], 1) == []
    assert "主谓一致：上篇 3 处 → 本篇 1 处，新上清单" in habit_lines(ps[:2], 2)[1]
    assert "连续做到 1/3 篇" in habit_lines(ps[:3], 3)[1]
    assert "从清单划掉" in habit_lines(ps, 5)[1]
    assert habit_lines(ps, 99) == []
    assert "主谓一致：3 1 0（连续做到 1/3）" in habits_overview(ps[:3])
    assert "已划掉：主谓一致" in habits_overview(ps)


def test_self_check_line():
    c = {"seconds": 75, "before": "he run fast", "after": "he runs fast"}
    assert self_check_line(c) == "交卷前自查：1 分 15 秒，改了 run→runs"
    assert "没有改动" in self_check_line({**c, "after": "he run fast"})
