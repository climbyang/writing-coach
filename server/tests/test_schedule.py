import random
from datetime import date, datetime, timedelta, timezone

from wcoach.schedule import Topic, pick_offers, remaining, week_start, writable_today

NOW = datetime(2027, 2, 10, 8, 0, tzinfo=timezone.utc)
QUOTA = {"narrative": 1, "information": 1, "persuasive": 2}


def bank():
    out = []
    for g, prefix in (("narrative", "n"), ("persuasive", "p"), ("information", "i")):
        for k in range(4):
            out.append(Topic(f"{prefix}-{k}", g, f"{g} {k}", "prompt"))
    return out


def test_week_start_sunday_maps_to_previous_monday():
    assert week_start(date(2027, 2, 14)) == date(2027, 2, 8)  # Sunday
    assert week_start(date(2027, 2, 8)) == date(2027, 2, 8)   # Monday


def test_remaining_counts_down_and_never_negative():
    left = remaining(QUOTA, ["persuasive", "narrative", "narrative"])
    assert left == {"narrative": 0, "persuasive": 1, "information": 1}


def test_offers_only_from_remaining_genres():
    left = remaining(QUOTA, ["narrative"])
    offers = pick_offers(left, bank(), {}, random.Random(1), now=NOW)
    assert len(offers) == 3
    assert all(t.genre != "narrative" for t in offers)


def test_offers_spread_across_genres():
    offers = pick_offers(remaining(QUOTA, []), bank(), {}, random.Random(2), now=NOW)
    assert {t.genre for t in offers} == {"narrative", "persuasive", "information"}


def test_offers_single_genre_left_all_that_genre():
    left = remaining(QUOTA, ["narrative", "information"])
    offers = pick_offers(left, bank(), {}, random.Random(3), now=NOW)
    assert len(offers) == 3 and all(t.genre == "persuasive" for t in offers)


def test_offers_prefer_unused_topics():
    topics = bank()
    used = {t.id: NOW - timedelta(days=1) for t in topics if t.id != "p-3"}
    left = {"narrative": 0, "persuasive": 1, "information": 0}
    offers = pick_offers(left, topics, used, random.Random(4), n=1, now=NOW)
    assert offers[0].id == "p-3"


def test_offers_fall_back_to_least_recent_when_exhausted():
    topics = bank()
    used = {t.id: NOW - timedelta(days=int(t.id[-1]) + 1) for t in topics}
    left = {"narrative": 0, "persuasive": 1, "information": 0}
    offers = pick_offers(left, topics, used, random.Random(5), n=2, now=NOW)
    assert [t.id for t in offers] == ["p-3", "p-2"]


def test_no_offers_when_week_done():
    assert pick_offers(remaining(QUOTA, ["narrative", "information", "persuasive", "persuasive"]),
                       bank(), {}, random.Random(6), now=NOW) == []


def test_not_writable_when_daily_max_reached_or_week_done():
    left = remaining(QUOTA, [])
    assert writable_today(0, 1, left)
    assert not writable_today(1, 1, left)
    done = remaining(QUOTA, ["narrative", "information", "persuasive", "persuasive"])
    assert not writable_today(0, 1, done)
