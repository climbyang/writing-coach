"""Parent commands and scheduled Telegram jobs (nightly report)."""
from __future__ import annotations

import json
import logging
import re
from datetime import time

from wcoach import plan, report, scan
from wcoach.notify import Command, Reply
from wcoach.rubric import GENRES
from wcoach.moves import MASTER_AT
from wcoach.writing import TIMER_PRESETS, iso, parse

log = logging.getLogger(__name__)

HELP = """可用命令：
/status 本周进度和当前状态
/plan narrative=1 information=1 persuasive=2  每周各文体篇数（不带参数查看当前）
/timer 42  写作时长（分钟，常用 42 / 30 / 15）
/daily 1  每天最多写几篇
/assign persuasive 题目 | 启发问题  指定下一篇的题目
/essay today 或 /essay 2027-02-10  查看当天作文全文
/report  立即发送今天的日报
/habits  孩子的检查单和各类错误的走势
/reward  星星、奖杯和奖励卡；/reward 50 1 hour of free time 设置每几颗星一张卡和兑换内容；/reward 0 关闭；/reward restart 清零重来（留一颗起步星，奖杯保留）
/fav 你最喜欢的一句 | 想说的话  发给孩子，下次打开 iPad 时看到
/pair  生成 iPad 配对链接（10 分钟内有效）"""

GENRE_ALIASES = {"narrative": "narrative", "n": "narrative", "记叙文": "narrative",
                 "persuasive": "persuasive", "p": "persuasive", "议论文": "persuasive",
                 "information": "information", "i": "information", "说明文": "information"}


def parse_plan(arg: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for part in arg.replace(",", " ").split():
        m = re.fullmatch(r"(\w+)=(\d{1,2})", part)
        if not m or m.group(1) not in GENRE_ALIASES:
            raise ValueError(f"看不懂“{part}”，格式例：narrative=1 persuasive=2")
        out[GENRE_ALIASES[m.group(1)]] = int(m.group(2))
    if not out:
        raise ValueError("至少写一项，例如 persuasive=2")
    if sum(out.values()) > 14:
        raise ValueError("每周总数不能超过 14")
    return out


class TelegramApp:
    def __init__(self, parts, notifier) -> None:
        self.parts = parts
        self.notifier = notifier

    # ---- scheduled ----------------------------------------------------------------------

    def jobs(self) -> list:
        return [self.nightly_report]

    async def nightly_report(self) -> None:
        s = self.parts.settings
        now = self.parts.clock().astimezone(s.tz)
        hh, mm = (int(x) for x in s.report_time.split(":"))
        today = now.date().isoformat()
        if now.time() < time(hh, mm) or self.parts.store.get_setting("last_report_date") == today:
            return
        busy = self.parts.store.one(
            "SELECT 1 FROM essays WHERE local_date = ? AND status IN "
            "('writing', 'assessing', 'reassessing')", (today,))
        if busy:
            return  # wait until the feedback for the piece in progress is in
        text = self.daily_text(today)
        if not text:
            return  # nothing written yet; a piece finished later tonight still gets reported
        if await self.notifier.send(text) is not False:
            self.parts.store.set_setting("last_report_date", today)

    # ---- data gathering -----------------------------------------------------------------

    def summaries(self, local_date: str) -> list[report.EssaySummary]:
        store, flow = self.parts.store, self.parts.flow
        out = []
        for r in store.all("SELECT * FROM essays WHERE local_date = ? ORDER BY id", (local_date,)):
            e = dict(r)
            minutes = [dict(m) for m in store.all(
                "SELECT * FROM essay_minutes WHERE essay_id = ?", (e["id"],))]
            exs = []
            for x in store.all("SELECT * FROM exercises WHERE essay_id = ? ORDER BY seq",
                               (e["id"],)):
                last = store.one("SELECT text, verdict FROM attempts WHERE exercise_id = ? "
                                 "ORDER BY n DESC LIMIT 1", (x["id"],))
                targets = json.loads(x["targets"])
                # The last accepted version, not today's text: later exercises may edit it too.
                kept = store.one("SELECT text FROM attempts WHERE exercise_id = ? AND "
                                 "verdict != 'try_again' ORDER BY n DESC LIMIT 1", (x["id"],))
                after = kept["text"] if kept else x["passage"]
                exs.append(report.ExerciseSummary(
                    x["kind"], x["skill"], x["quote"], x["status"], x["attempts"],
                    x["hint_level"], last["text"] if last else None,
                    last["verdict"] if last else None, x["habit"], x["passage"], after,
                    len(targets), len(plan.remaining_targets(after, targets))))
            found = flow.habits.errors(e["id"])
            out.append(report.EssaySummary(
                e, minutes, flow.assessment(e["id"], "draft"),
                flow.assessment(e["id"], "revision"), exs,
                report.habit_lines(flow.habits.pieces(), e["id"]), self._self_check(e),
                None if found is None else
                (len(found), len(scan.still_there(e["revision_text"] or "", found))),
                self.parts.writing.plan_view(e["id"], e["genre"])["answers"],
                self._move(e), flow.rewards.for_essay(e["id"])))
        return out

    def _move(self, e: dict) -> tuple[str, bool, int, int] | None:
        book = self.parts.flow.moves
        before = book.ladder(e["genre"], before=e["id"])
        drafts = book.drafts(e["genre"], through=e["id"])
        if before.active is None or not drafts or drafts[-1][0] != e["id"]:
            return None
        shown = before.active.id in drafts[-1][1]
        return before.active.zh, shown, before.count + shown, MASTER_AT

    def _self_check(self, e: dict) -> dict | None:
        r = self.parts.store.one("SELECT * FROM self_checks WHERE essay_id = ?", (e["id"],))
        if r is None or not e["submitted_at"]:
            return None
        secs = (parse(e["submitted_at"]) - parse(r["opened_at"])).total_seconds()
        return {"seconds": max(0, int(secs)), "before": r["text_before"],
                "after": e["draft_text"], "caught": r["caught"]}

    def week_line(self) -> str:
        prog = self.parts.writing.week_progress()
        parts = [f"{report.GENRE_ZH[g]} {prog['quota'][g] - prog['left'][g]}/{prog['quota'][g]}"
                 for g in GENRES if prog["quota"][g] > 0]
        return "本周：" + ("，".join(parts) if parts else "未安排")

    def daily_text(self, local_date: str) -> str | None:
        rewards = self.parts.flow.rewards
        due = rewards.next_card_at()
        stars = f"⭐ 累计 {rewards.total()} 颗星" + (f"，下一张奖励卡在 {due} 颗" if due else "")
        return report.daily(local_date, self.summaries(local_date),
                            f"{self.week_line()}\n{stars}")

    # ---- commands -----------------------------------------------------------------------

    async def handle(self, cmd: Command) -> Reply | None:
        try:
            return await self._dispatch(cmd)
        except ValueError as exc:
            return Reply(f"❌ {exc}")

    async def _dispatch(self, cmd: Command) -> Reply | None:
        w = self.parts.writing
        name, arg = cmd.name, cmd.arg.strip()
        if name in ("", "start", "help"):
            return Reply(HELP)
        if name == "status":
            state = w.today()
            mode_zh = {"offers": "等待选题", "done_today": "今天已完成",
                       "week_done": "本周已完成"}.get(state["mode"],
                                                     report.STATUS_ZH.get(state["mode"], state["mode"]))
            return Reply(f"{self.week_line()}\n当前：{mode_zh}\n写作时长 {w.timer_min()} 分钟，"
                         f"每天最多 {w.daily_max()} 篇\n今天 AI 调用 "
                         f"{self.parts.flow.guard.used_today()} 次")
        if name == "plan":
            if not arg:
                q = w.quota()
                return Reply("每周配额：" + "，".join(f"{report.GENRE_ZH[g]} {q[g]}" for g in GENRES))
            new = {**w.quota(), **parse_plan(arg)}
            w.set_quota(new)
            return Reply("✅ 已更新每周配额：" + "，".join(
                f"{report.GENRE_ZH[g]} {new[g]}" for g in GENRES))
        if name == "timer":
            if not arg.isdigit():
                raise ValueError(f"用法：/timer 42（常用 {' / '.join(map(str, TIMER_PRESETS))}）")
            w.set_timer(int(arg))
            return Reply(f"✅ 写作时长改为 {int(arg)} 分钟（从下一篇开始）")
        if name == "daily":
            if not arg.isdigit():
                raise ValueError("用法：/daily 1")
            w.set_daily_max(int(arg))
            return Reply(f"✅ 每天最多 {int(arg)} 篇")
        if name == "assign":
            genre_word, _, rest = arg.partition(" ")
            genre = GENRE_ALIASES.get(genre_word.lower())
            title, _, prompt = rest.partition("|")
            if not genre or not title.strip():
                raise ValueError("用法：/assign persuasive 题目 | 启发问题")
            t = w.assign_topic(genre, title.strip(), (prompt.strip() or title.strip()))
            return Reply(f"✅ 下一篇将是{report.GENRE_ZH[genre]}《{t.title}》")
        if name == "essay":
            day = self.parts.writing.local_date().isoformat() if arg in ("", "today") else arg
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                raise ValueError("用法：/essay today 或 /essay 2027-02-10")
            rows = self.parts.store.all("SELECT * FROM essays WHERE local_date = ? ORDER BY id",
                                        (day,))
            if not rows:
                return Reply(f"{day} 没有作文。")
            out = []
            for e in rows:
                out.append(f"《{e['title']}》初稿：\n{e['draft_text'] or '（空）'}")
                if e["revision_text"] and e["revision_submitted_at"]:
                    out.append(f"《{e['title']}》修改稿：\n{e['revision_text']}")
            return Reply("\n\n".join(out))
        if name == "habits":
            return Reply(report.habits_overview(self.parts.flow.habits.pieces()))
        if name == "reward":
            rewards = self.parts.flow.rewards
            if arg == "restart":
                rewards.restart()
            elif arg:
                step, _, treat = arg.partition(" ")
                if not step.isdigit():
                    raise ValueError("用法：/reward 50 1 hour of free time（0 为关闭）")
                rewards.set_plan(int(step), treat.strip() or None)
                await rewards.issue_cards()
            return Reply(rewards.status_zh())
        if name == "fav":
            quote, _, comment = arg.partition("|")
            if not quote.strip():
                raise ValueError("用法：/fav 你最喜欢的一句 | 想说的话")
            last = self.parts.store.one("SELECT id, title FROM essays ORDER BY id DESC LIMIT 1")
            self.parts.store.exec(
                "INSERT INTO reader_notes(essay_id, quote, comment, created_at) "
                "VALUES(?, ?, ?, ?)", (last["id"] if last else None, quote.strip()[:400],
                                       comment.strip()[:400], iso(self.parts.clock())))
            return Reply("✅ 已留言，孩子下次打开 iPad 时会看到。")
        if name == "report":
            text = self.daily_text(self.parts.writing.local_date().isoformat())
            return Reply(text or "今天还没有写作。")
        if name == "pair":
            code = self.parts.auth.new_pair_code(self.parts.clock())
            url = f"{self.parts.settings.server_url.rstrip('/')}/pair?code={code}"
            return Reply(f"配对码：{code}（10 分钟内有效，只能用一次）\n"
                         f"在 iPad 主屏幕的写作 App 里输入这个码；或用 Safari 打开：\n{url}")
        return Reply("不认识这个命令。\n\n" + HELP)
