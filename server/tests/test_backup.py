import sqlite3
from datetime import date

from wcoach.backup import backup_once
from wcoach.store import Store


def test_backup_prunes_older_than_30_days(tmp_path):
    store = Store(tmp_path / "live.db")
    store.set_setting("quota", {"narrative": 1})
    folder = tmp_path / "backups"
    folder.mkdir()
    old = folder / "wcoach-2027-01-01.db"
    recent = folder / "wcoach-2027-01-20.db"
    old.write_bytes(b"x")
    recent.write_bytes(b"x")
    made = backup_once(store, folder, date(2027, 2, 10), keep_days=30)
    assert made == folder / "wcoach-2027-02-10.db"
    assert not old.exists() and recent.exists()
    db = sqlite3.connect(made)
    assert db.execute("SELECT value FROM settings WHERE key='quota'").fetchone()[0] == '{"narrative": 1}'
    db.close()
    assert backup_once(store, folder, date(2027, 2, 10), keep_days=30) is None
    store.close()
