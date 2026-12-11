import pytest

from wcoach.rubric import CRITERIA, max_full, total


def _all(genre, level=1):
    return {c.id: level for c in CRITERIA[genre]}


def test_narrative_max_is_47():
    assert max_full("narrative") == 47


def test_persuasive_max_is_48():
    assert max_full("persuasive") == 48


def test_information_max_is_48():
    assert max_full("information") == 48


def test_each_genre_has_ten_unique_criteria():
    for genre, crits in CRITERIA.items():
        ids = [c.id for c in crits]
        assert len(ids) == 10 and len(set(ids)) == 10, genre


def test_total_sums_levels():
    t = total("narrative", _all("narrative", 2))
    assert (t.score, t.max_assessed, t.max_full) == (20, 47, 47)


def test_total_excludes_none():
    levels = _all("narrative", 1)
    levels["spelling"] = None
    t = total("narrative", levels)
    assert t.score == 9
    assert t.max_assessed == 47 - 6


def test_total_hidden_below_70_percent():
    levels = _all("persuasive", 1)
    for cid in ("audience", "sentence_structure", "spelling", "ideas"):  # 6+6+6+5 = 23 of 48
        levels[cid] = None
    assert total("persuasive", levels) is None


def test_total_rejects_out_of_range():
    levels = _all("narrative", 1)
    levels["paragraphing"] = 3
    with pytest.raises(ValueError):
        total("narrative", levels)
