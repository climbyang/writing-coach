"""Language-model access: one JSON-in/JSON-out call behind a small protocol.

DeepSeekProvider talks to any OpenAI-compatible /chat/completions endpoint; MockProvider
replays canned replies for tests and offline runs. Callers never log prompts or replies,
because both contain the child's writing.

On DeepSeek itself a reply schema is sent as a strict tool call, which holds the model to
the shape; plain JSON mode sometimes returned broken JSON. Thinking stays on where judgement
matters (it also makes temperature irrelevant) and off for listing tasks.
"""
from __future__ import annotations

import asyncio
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
MAX_TOKENS = 32000
# Busy or briefly broken: worth one more request after a short wait.
RETRY_STATUS = (429, 500, 502, 503)
RETRY_WAIT_S = 2.0
SUBMIT = "submit"


class LLMError(RuntimeError):
    """Messages are logged and shown to the parent: never put reply text in them."""


class LLMBadReply(LLMError):
    """The model answered, but unusably (cut off, empty, not JSON); worth asking again."""


class Provider(Protocol):
    async def complete_json(self, system: str, user: str, *, model: str,
                            timeout: float, think: bool = True,
                            schema: dict | None = None) -> dict: ...


class DeepSeekProvider:
    def __init__(self, api_key: str, base_url: str, client: httpx.AsyncClient) -> None:
        self._key = api_key
        base = base_url.rstrip("/")
        self._deepseek = httpx.URL(base).host == "api.deepseek.com"
        self._url = base + "/chat/completions"
        self._strict_url = base + "/beta/chat/completions"  # strict tools are a beta feature
        self._http = client

    async def complete_json(self, system: str, user: str, *, model: str,
                            timeout: float, think: bool = True,
                            schema: dict | None = None) -> dict:
        if not self._key:
            raise LLMError("no API key configured")
        strict = schema is not None and self._deepseek
        if strict:
            system += f"\n\nCall the {SUBMIT} function exactly once with the result."
        body: dict = {
            "model": model,
            "max_tokens": MAX_TOKENS,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
        }
        if self._deepseek:
            body["thinking"] = {"type": "enabled" if think else "disabled"}
        if strict:
            body["tools"] = [{"type": "function", "function": {
                "name": SUBMIT, "description": "Hand in the finished result.",
                "strict": True, "parameters": schema}}]
            if not think:  # a forced call is refused while thinking
                body["tool_choice"] = {"type": "function", "function": {"name": SUBMIT}}
        else:
            body["response_format"] = {"type": "json_object"}
        resp = await self._post(self._strict_url if strict else self._url, body, timeout)
        try:
            choice = resp.json()["choices"][0]
            message = choice["message"]
            calls = message.get("tool_calls") or []
            text = (calls[0]["function"]["arguments"] if calls else message.get("content")) or ""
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

    async def _post(self, url: str, body: dict, timeout: float) -> httpx.Response:
        for last in (False, True):
            try:
                resp = await self._http.post(url, json=body, timeout=timeout,
                                             headers={"Authorization": f"Bearer {self._key}"})
            except httpx.HTTPError as exc:
                raise LLMError(f"request failed: {type(exc).__name__}") from exc
            if resp.status_code == 200:
                return resp
            if last or resp.status_code not in RETRY_STATUS:
                break
            await asyncio.sleep(RETRY_WAIT_S)
        raise LLMError(f"HTTP {resp.status_code}")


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
                            timeout: float, think: bool = True,
                            schema: dict | None = None) -> dict:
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
