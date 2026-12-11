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


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Auth:
    def __init__(self, store: Store, allowed_ips: frozenset[str]) -> None:
        self.store = store
        self.allowed_ips = allowed_ips

    def ip_allowed(self, ip: str) -> bool:
        return ip in self.allowed_ips

    def new_pair_code(self, now: datetime) -> str:
        code = secrets.token_urlsafe(9)
        self.store.exec("INSERT INTO pair_codes(code, expires_at) VALUES(?, ?)",
                        (code, iso(now + CODE_TTL)))
        return code

    def redeem(self, code: str, now: datetime) -> str | None:
        with self.store.tx() as db:
            r = db.execute("SELECT expires_at, used FROM pair_codes WHERE code = ?",
                           (code,)).fetchone()
            if r is None or r["used"] or now > parse(r["expires_at"]):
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
