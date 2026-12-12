"""Device pairing: a one-time code from Telegram buys a long-lived bearer token.

Only token hashes are stored. Every API request must also come from an allowlisted IP.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from wcoach.store import Store
from wcoach.writing import iso, parse

CODE_TTL = timedelta(minutes=10)
# Codes are 6 digits so they can be typed into the home-screen app (which cannot open
# links). Too many wrong guesses void every outstanding code.
MAX_FAILURES = 10


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Auth:
    def __init__(self, store: Store, allowed_ips: frozenset[str]) -> None:
        self.store = store
        self.allowed_ips = allowed_ips

    def ip_allowed(self, ip: str) -> bool:
        return ip in self.allowed_ips

    def new_pair_code(self, now: datetime) -> str:
        with self.store.tx() as db:
            while True:
                code = f"{secrets.randbelow(10**6):06d}"
                if db.execute("SELECT 1 FROM pair_codes WHERE code = ?", (code,)).fetchone() is None:
                    break
            db.execute("INSERT INTO pair_codes(code, expires_at) VALUES(?, ?)",
                       (code, iso(now + CODE_TTL)))
        self.store.set_setting("pair_failures", 0)
        return code

    def redeem(self, code: str, now: datetime) -> str | None:
        with self.store.tx() as db:
            r = db.execute("SELECT expires_at, used FROM pair_codes WHERE code = ?",
                           (code,)).fetchone()
            if r is None or r["used"] or now > parse(r["expires_at"]):
                fails = int(self.store.get_setting("pair_failures", 0) or 0) + 1
                self.store.set_setting("pair_failures", fails)
                if fails >= MAX_FAILURES:
                    db.execute("UPDATE pair_codes SET used = 1 WHERE used = 0")
                return None
            db.execute("UPDATE pair_codes SET used = 1 WHERE code = ?", (code,))
            token = secrets.token_urlsafe(32)
            db.execute("INSERT INTO devices(token_hash, paired_at) VALUES(?, ?)",
                       (_hash(token), iso(now)))
        return token

    def token_ok(self, token: str) -> bool:
        if not token:
            return False
        want = _hash(token)
        ok = False
        for r in self.store.all("SELECT token_hash FROM devices"):
            ok |= hmac.compare_digest(want, r["token_hash"])
        return ok
