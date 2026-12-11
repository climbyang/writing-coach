"""Nightly database copy with SQLite's online backup API, pruned after keep_days."""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from wcoach.store import Store

log = logging.getLogger(__name__)
PREFIX = "wcoach-"


def backup_once(store: Store, folder: Path, today: date, keep_days: int) -> Path | None:
    """Write folder/wcoach-YYYY-MM-DD.db unless it exists; delete copies older than keep_days.
    Returns the new file, or None when today's copy was already there."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{PREFIX}{today.isoformat()}.db"
    made = None
    if not target.exists():
        tmp = target.with_suffix(".tmp")
        dst = sqlite3.connect(tmp)
        try:
            with store._lock:  # one consistent snapshot, no writes in between
                store.connection.backup(dst)
        finally:
            dst.close()
        tmp.replace(target)
        made = target
        log.info("backup written: %s", target.name)
    cutoff = today - timedelta(days=keep_days)
    for f in folder.glob(f"{PREFIX}*.db"):
        try:
            day = date.fromisoformat(f.stem[len(PREFIX):])
        except ValueError:
            continue
        if day < cutoff:
            f.unlink()
            log.info("backup pruned: %s", f.name)
    return made
