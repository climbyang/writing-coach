"""Language-model access: one JSON-in/JSON-out call behind a small protocol.

DeepSeekProvider talks to any OpenAI-compatible /chat/completions endpoint; MockProvider
replays canned replies for tests and offline runs. Callers never log prompts or replies,
because both contain the child's writing.
"""
from __future__ import annotations

import json
import logging
from collections import deque
from datetime import date
from typing import Callable, Protocol

import httpx

from wcoach.store import Store

log = logging.getLogger(__name__)

# Covers hidden reasoning plus the answer. An assessment typically uses 4000-8000 tokens, but
# reasoning length varies a lot between runs (over 11000 seen), so leave generous headroom.
MAX_TOKENS = 16000


class LLMError(RuntimeError):
    """Messages are logged and shown to the parent: never put reply text in them."""


class LLMBadReply(LLMError):
    """The model answered, but unusably (cut off, empty, not JSON); worth asking again."""


class Provider(Protocol):
    async def complete_json(self, system: str, user: str, *, model: str,
                            timeout: float) -> dict: ...


class DeepSeekProvider:
    def __init__(self, api_key: str, base_url: str, client: httpx.AsyncClient) -> None:
        self._key = api_key
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._http = client

    async def complete_json(self, system: str, user: str, *, model: str,
                            timeout: float) -> dict:
        if not self._key:
            raise LLMError("no API key configured")
        body = {
            "model": model,
            "temperature": 0.3,
            "max_tokens": MAX_TOKENS,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
        }
        try:
            resp = await self._http.post(self._url, json=body, timeout=timeout,
                                         headers={"Authorization": f"Bearer {self._key}"})
        except httpx.HTTPError as exc:
            raise LLMError(f"request failed: {type(exc).__name__}") from exc
        if resp.status_code != 200:
            raise LLMError(f"HTTP {resp.status_code}")
        try:
            choice = resp.json()["choices"][0]
            text = choice["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMBadReply(f"unexpected reply shape: {type(exc).__name__}") from exc
        if choice.get("finish_reason") == "length":
            raise LLMBadReply(f"reply hit the token limit ({MAX_TOKENS})")
        if not text.strip():
            raise LLMBadReply(f"empty reply (finish_reason={choice.get('finish_reason')!r})")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise LLMBadReply("reply is not JSON") from exc
        if not isinstance(data, dict):
            raise LLMBadReply("reply JSON is not an object")
        return data


class MockProvider:
    """Returns queued replies in order; an Exception in the queue is raised instead."""

    def __init__(self, replies: list[dict | Exception] | None = None,
                 fallback: Callable[[str, str], dict] | None = None) -> None:
        self.replies: deque[dict | Exception] = deque(replies or [])
        self.fallback = fallback
        self.calls: list[tuple[str, str, str]] = []

    def queue(self, *replies: dict | Exception) -> None:
        self.replies.extend(replies)

    async def complete_json(self, system: str, user: str, *, model: str,
                            timeout: float) -> dict:
        self.calls.append((system, user, model))
        if self.replies:
            reply = self.replies.popleft()
        elif self.fallback is not None:
            reply = self.fallback(system, user)
        else:
            raise LLMError("mock has no reply queued")
        if isinstance(reply, Exception):
            raise reply
        return reply


class UsageGuard:
    """Counts calls per local day and refuses past the cap, so a bug cannot loop on a
    paid API all night."""

    def __init__(self, store: Store, daily_cap: int, today: Callable[[], date]) -> None:
        self._store = store
        self._cap = daily_cap
        self._today = today

    def charge(self) -> None:
        day = self._today().isoformat()
        with self._store.tx() as db:
            row = db.execute("SELECT calls FROM llm_usage WHERE day = ?", (day,)).fetchone()
            calls = row["calls"] if row else 0
            if calls >= self._cap:
                raise LLMError("daily cap reached")
            db.execute("INSERT INTO llm_usage(day, calls) VALUES(?, 1) ON CONFLICT(day) "
                       "DO UPDATE SET calls = calls + 1", (day,))

    def used_today(self) -> int:
        row = self._store.one("SELECT calls FROM llm_usage WHERE day = ?",
                              (self._today().isoformat(),))
        return row["calls"] if row else 0
