"""Weekly genre quotas and daily topic offers (pure functions)."""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from wcoach.rubric import GENRES, Genre

# A topic used within this many days is avoided while fresher ones exist.
RECENT_DAYS = 60


@dataclass(frozen=True)
class Topic:
    id: str
    genre: Genre
    title: str
    prompt: str


def week_start(local_date: date) -> date:
    """Monday of the week containing local_date."""
    return local_date - timedelta(days=local_date.weekday())


def remaining(quota: dict[Genre, int], done_genres: list[Genre]) -> dict[Genre, int]:
    left = {g: max(0, int(quota.get(g, 0))) for g in GENRES}
    for g in done_genres:
        if left.get(g, 0) > 0:
            left[g] -= 1
    return left


def writable_today(written_today: int, daily_max: int, left: dict[Genre, int]) -> bool:
    return written_today < daily_max and any(v > 0 for v in left.values())


def pick_offers(left: dict[Genre, int], topics: list[Topic], last_used: dict[str, datetime],
                rng: random.Random, n: int = 3, now: datetime | None = None) -> list[Topic]:
    """Offer up to n topics, only from genres with quota left, spread across those genres.

    Within a genre, topics not used in the last RECENT_DAYS come first in random order;
    once those run out, the least recently used are offered, so a small bank never
    yields an empty list.
    """
    genres = [g for g in GENRES if left.get(g, 0) > 0]
    if not genres:
        return []
    cutoff = (now - timedelta(days=RECENT_DAYS)) if now else None

    def ranked(genre: Genre) -> list[Topic]:
        pool = [t for t in topics if t.genre == genre]
        fresh = [t for t in pool if t.id not in last_used
                 or (cutoff is not None and last_used[t.id] < cutoff)]
        stale = sorted((t for t in pool if t not in fresh), key=lambda t: last_used[t.id])
        rng.shuffle(fresh)
        return fresh + stale

    queues = {g: ranked(g) for g in genres}
    picked: list[Topic] = []
    while len(picked) < n and any(queues.values()):
        for g in genres:
            if len(picked) >= n:
                break
            if queues[g]:
                picked.append(queues[g].pop(0))
    return picked
