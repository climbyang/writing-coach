import sqlite3

import pytest

from wcoach.store import Store
from wcoach.writing import Closed


def test_self_check_keeps_the_first_snapshot(store, writing, clock):
    e = writing.start(writing.today()["offers"][0]["id"])
    writing.save_draft(e["id"], "he run", 0)
    writing.open_self_check(e["id"])
    writing.save_draft(e["id"], "he runs", 1)
    clock.advance(seconds=90)
    writing.open_self_check(e["id"])
    row = store.one("SELECT * FROM self_checks")
    assert row["text_before"] == "he run" and row["opened_at"] == e["started_at"]
    writing.submit(e["id"])
    with pytest.raises(Closed):
        writing.open_self_check(e["id"])


def test_old_database_gains_the_new_columns(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE exercises (id INTEGER PRIMARY KEY AUTOINCREMENT, "
               "essay_id INTEGER NOT NULL, seq INTEGER NOT NULL, skill TEXT NOT NULL, "
               "kind TEXT NOT NULL, quote TEXT NOT NULL, why TEXT NOT NULL, status TEXT NOT NULL,"
               " hint_level INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, "
               "last_prompt TEXT NOT NULL DEFAULT '', UNIQUE (essay_id, seq))")
    db.execute("INSERT INTO exercises(essay_id, seq, skill, kind, quote, why, status) "
               "VALUES(1, 1, 's', 'mechanical', 'q', '{}', 'done')")
    db.commit()
    db.close()
    for _ in range(2):  # opening twice must be harmless
        store = Store(path)
        row = store.one("SELECT * FROM exercises")
        assert row["habit"] == "" and row["targets"] == "[]" and row["span_start"] is None
        store.close()
