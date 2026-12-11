import random
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from wcoach.schedule import Topic
from wcoach.store import Store
from wcoach.writing import WritingService

TZ = ZoneInfo("Etc/GMT-10")
# Wednesday 2027-02-10 09:00 local
START = datetime(2027, 2, 9, 23, 0, tzinfo=timezone.utc)

BANK = [Topic(f"{p}-{k}", g, f"{g} {k}", f"Write about {g} {k}.")
        for g, p in (("narrative", "n"), ("persuasive", "p"), ("information", "i"))
        for k in range(3)]


class Clock:
    def __init__(self, now: datetime = START) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store() -> Store:
    return Store(":memory:")


@pytest.fixture
def writing(store: Store, clock: Clock) -> WritingService:
    svc = WritingService(store, TZ, default_quota={"narrative": 1, "information": 1,
                                                   "persuasive": 2},
                         default_timer_min=42, default_daily_max=1, clock=clock,
                         rng=random.Random(7))
    svc.sync_topics(BANK)
    return svc
