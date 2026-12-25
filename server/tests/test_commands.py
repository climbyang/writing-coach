from dataclasses import replace
from datetime import timedelta

import pytest

from wcoach.app import Parts
from wcoach.auth import Auth
from wcoach.config import Settings
from wcoach.flow import Flow, FlowConfig
from wcoach.llm import MockProvider, UsageGuard
from wcoach.notify import Command, TelegramBot, split_message
from wcoach.telegram_app import TelegramApp, parse_plan

from conftest import TZ


class Sink:
    def __init__(self):
        self.sent = []
        self.fail = False

    async def send(self, text, buttons=None):
        if self.fail:
            return False
        self.sent.append(text)
        return True


@pytest.fixture
def tg(store, writing, clock):
    s = replace(Settings(), timezone="Etc/GMT-10", report_time="20:30",
                server_url="http://192.168.1.20:8780")
    guard = UsageGuard(store, 10, lambda: writing.local_date())
    flow = Flow(store, writing, MockProvider(), guard,
                FlowConfig(5, {}, "m", "m"), Sink(), clock)
    parts = Parts(s, store, writing, Auth(store, frozenset()), flow, clock)
    sink = Sink()
    return TelegramApp(parts, sink), sink


def cmd(name, arg=""):
    return Command(1, 1, name, arg)


async def test_plan_command_parses_and_rejects_bad_input(tg, writing):
    app, _ = tg
    r = await app.handle(cmd("plan", "persuasive=3 n=0"))
    assert r.text.startswith("✅")
    assert writing.quota() == {"narrative": 0, "persuasive": 3, "information": 1}
    bad = await app.handle(cmd("plan", "poetry=2"))
    assert bad.text.startswith("❌")
    assert writing.quota()["persuasive"] == 3
    with pytest.raises(ValueError):
        parse_plan("persuasive=15")


async def test_timer_and_assign(tg, writing):
    app, _ = tg
    assert (await app.handle(cmd("timer", "15"))).text.startswith("✅")
    assert writing.timer_min() == 15
    assert (await app.handle(cmd("timer", "abc"))).text.startswith("❌")
    r = await app.handle(cmd("assign", "persuasive Pets at school | Should pets come to class?"))
    assert "议论文《Pets at school》" in r.text
    assert writing.today()["offers"][0]["title"] == "Pets at school"


async def test_pair_link_uses_server_url(tg):
    app, _ = tg
    r = await app.handle(cmd("pair"))
    assert "http://192.168.1.20:8780/pair?code=" in r.text


async def test_report_sent_once_per_day(tg, writing, clock, store):
    app, sink = tg
    e = writing.start(writing.today()["offers"][0]["id"])
    writing.save_draft(e["id"], "My essay text.", 0)
    writing.submit(e["id"])
    store.exec("UPDATE essays SET status = 'coaching' WHERE id = ?", (e["id"],))
    await app.nightly_report()          # 09:00 local: too early
    assert sink.sent == []
    clock.advance(hours=12)             # 21:00 local
    await app.nightly_report()
    await app.nightly_report()
    assert len(sink.sent) == 1 and "写作日报" in sink.sent[0]


async def test_no_report_on_a_day_without_writing(tg, clock):
    app, sink = tg
    clock.advance(hours=12)
    await app.nightly_report()
    assert sink.sent == []


async def test_non_allowlisted_chat_ignored():
    handled = []

    async def handler(c):
        handled.append(c)

    bot = TelegramBot("t", frozenset({42}), client=None)  # type: ignore[arg-type]
    await bot.process_update({"update_id": 1, "message": {"from": {"id": 7}, "chat": {"id": 7},
                                                          "text": "/status"}}, handler)
    assert handled == []


def test_split_message_respects_limit():
    parts = split_message("\n".join(["x" * 30] * 10), limit=100)
    assert all(len(p) <= 100 for p in parts) and "".join(parts).count("x") == 300


async def test_report_waits_for_late_writing_and_failed_delivery(tg, writing, clock, store):
    app, sink = tg
    clock.advance(hours=12)             # 21:00 local, nothing written yet
    await app.nightly_report()
    e = writing.start(writing.today()["offers"][0]["id"])
    writing.save_draft(e["id"], "Late essay.", 0)
    writing.submit(e["id"])
    await app.nightly_report()          # still being assessed: wait
    assert sink.sent == []
    store.exec("UPDATE essays SET status = 'coaching' WHERE id = ?", (e["id"],))
    sink.fail = True
    await app.nightly_report()          # Telegram down: not marked as sent
    sink.fail = False
    await app.nightly_report()
    assert len(sink.sent) == 1


async def test_null_notifier_never_logs_text(caplog):
    import logging
    from wcoach.notify import NullNotifier
    caplog.set_level(logging.INFO)
    await NullNotifier().send("Ali wrote: my secret essay sentence")
    assert "secret" not in caplog.text and "Ali" not in caplog.text


def test_request_urls_with_bot_token_are_not_logged():
    import logging
    from wcoach.cli import setup_logging
    setup_logging()
    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)


async def test_reward_command_shows_sets_and_restarts(tg):
    app, _ = tg
    rewards = app.parts.flow.rewards
    rewards.give("test", 1, 7, "n")
    assert "7" in (await app.handle(cmd("reward"))).text
    assert (await app.handle(cmd("reward", "20 an ice cream"))).text
    assert rewards.plan() == (20, "an ice cream")
    assert (await app.handle(cmd("reward", "soon"))).text.startswith("❌")
    await app.handle(cmd("reward", "restart"))
    assert rewards.total() == 1 and rewards.plan() == (20, "an ice cream")


async def test_fav_leaves_the_child_a_note(tg, store):
    app, _ = tg
    assert (await app.handle(cmd("fav", "the sea was loud | I could hear it"))).text.startswith("✅")
    note = store.one("SELECT quote, comment, seen_at FROM reader_notes")
    assert (note["quote"], note["comment"], note["seen_at"]) == (
        "the sea was loud", "I could hear it", None)
    assert (await app.handle(cmd("fav", " | nothing quoted"))).text.startswith("❌")
