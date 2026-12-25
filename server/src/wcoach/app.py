"""Composition root: one process serving the LAN API, background jobs and Telegram."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import replace, dataclass
from datetime import datetime
from typing import Callable

import httpx
import uvicorn

from wcoach import devmock
from wcoach.backup import backup_once
from wcoach.auth import Auth
from wcoach.config import Settings
from wcoach.flow import Flow, FlowConfig
from wcoach.habits import split_out_a_an
from wcoach.http import build_app
from wcoach.llm import DeepSeekProvider, MockProvider, Provider, UsageGuard
from wcoach.store import Store
from wcoach.writing import WritingService, load_bank, utcnow

log = logging.getLogger(__name__)
LOOP_SECONDS = 15


@dataclass
class Parts:
    settings: Settings
    store: Store
    writing: WritingService
    auth: Auth
    flow: Flow
    clock: Callable[[], datetime]


def build_parts(s: Settings, provider: Provider, notify, clock=utcnow) -> Parts:
    store = Store(s.data_dir / "wcoach.db")
    writing = WritingService(store, s.tz, default_quota=s.default_quota,
                             default_timer_min=s.default_timer_min,
                             default_daily_max=s.default_daily_max, clock=clock)
    guard = UsageGuard(store, s.llm.daily_cap, lambda: writing.local_date())
    cfg = FlowConfig(year_target=s.year_target, redact_names=s.redact_names,
                     assess_model=s.llm.assess_model, coach_model=s.llm.coach_model,
                     assess_timeout_s=s.llm.assess_timeout_s,
                     coach_timeout_s=s.llm.coach_timeout_s,
                     assess_samples=max(1, s.llm.assess_samples),
                     scan_samples=max(1, s.llm.scan_samples))
    flow = Flow(store, writing, provider, guard, cfg, notify, clock)
    return Parts(s, store, writing, Auth(store, s.ipad_ips), flow, clock)


async def background(parts: Parts, extra: list[Callable[[], object]]) -> None:
    while True:
        try:
            for eid in parts.writing.autosubmit_due():
                parts.flow.schedule_assessment(eid)
            for job in extra:
                result = job()
                if asyncio.iscoroutine(result):
                    await result
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("background loop error")
        await asyncio.sleep(LOOP_SECONDS)


async def run(s: Settings, *, mock: bool = False) -> None:
    async with httpx.AsyncClient() as http:
        provider: Provider = (MockProvider(fallback=devmock.reply) if mock else
                              DeepSeekProvider(s.llm_api_key, s.llm.base_url, http))
        from wcoach.notify import build_notifier
        holder: dict[str, Store] = {}
        if mock:
            # A local test run must never poll the real bot: Telegram allows one poller per
            # token, so it would steal the live server's updates.
            s = replace(s, telegram_token="")
        notifier, poll = build_notifier(
            s, http, lambda: holder["store"].get_setting("tg_offset"),
            lambda o: holder["store"].set_setting("tg_offset", o))

        async def notify(text: str) -> None:
            await notifier.send(text)

        parts = build_parts(s, provider, notify)
        holder["store"] = parts.store
        parts.writing.sync_topics(load_bank(s.topics_file))
        split_out_a_an(parts.store)
        parts.flow.rewards.backfill()
        parts.flow.resume_pending()
        from wcoach.telegram_app import TelegramApp
        tg = TelegramApp(parts, notifier)
        server = uvicorn.Server(uvicorn.Config(
            build_app(parts.auth, parts.writing, parts.flow, web_dir=s.web_dir,
                      clock=parts.clock),
            host=s.host, port=s.port, log_level="warning", proxy_headers=False))
        def nightly_backup() -> None:
            backup_once(parts.store, s.data_dir / "backups", parts.writing.local_date(),
                        s.backup_keep_days)

        tasks = [asyncio.create_task(server.serve()),
                 asyncio.create_task(background(
                     parts, [*tg.jobs(), nightly_backup, parts.flow.rewards.issue_cards]))]
        if poll is not None:
            tasks.append(asyncio.create_task(poll(tg.handle)))
        log.info("writing coach listening on %s:%s (%s)", s.host, s.port,
                 "mock model" if mock else s.llm.assess_model)
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await parts.flow.wait_idle()
            parts.store.close()
