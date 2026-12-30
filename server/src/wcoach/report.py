"""Parent-facing report text (Chinese), built from already-loaded data. Pure functions."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from wcoach.habits import CLEAN_TO_RETIRE, HABITS, Piece, profile
from wcoach.passages import word_changes

GENRE_ZH = {"narrative": "记叙文", "persuasive": "议论文", "information": "说明文"}
KIND_ZH = {"mechanical": "规则", "thinking": "思考"}
STATUS_ZH = {"writing": "还在写", "assessing": "等待点评", "assess_failed": "点评失败待重试",
             "coaching": "订正练习中", "revising": "改写中", "reassessing": "等待重评",
             "reassess_failed": "重评失败待重试", "done": "已完成",
             "blank": "没有动笔，已关闭，不计篇数"}
VERDICT_ZH = {"correct": "✅", "partly_correct": "◐", "try_again": "✗"}
BURST_WORDS = 60  # words added within one minute that earn a neutral note


@dataclass
class ExerciseSummary:
    kind: str
    skill: str
    quote: str
    status: str
    attempts: int
    hint_level: int
    last_attempt: str | None
    last_verdict: str | None
    habit: str = ""
    before: str = ""      # the passage as first written; empty for old exercises
    after: str = ""
    slips: int = 0
    slips_left: int = 0


@dataclass
class EssaySummary:
    essay: dict
    minutes: list[dict]
    draft: dict | None
    revision: dict | None
    exercises: list[ExerciseSummary] = field(default_factory=list)
    habits: list[str] = field(default_factory=list)
    self_check: dict | None = None
    errors: tuple[int, int] | None = None  # found in the draft, still in the improved text
    plan: list[str] | None = None
    move: tuple[str, bool, int, int] | None = None  # name, shown, drafts showing it, needed
    stars: list[dict] = field(default_factory=list)


def failure_zh(reason: str) -> str:
    """Why a marking failed and what the parent can do; the raw reason stays for the log."""
    if reason == "daily cap reached":
        text = "今天的 AI 调用次数用完了，明天再在 iPad 上点“Try again”。"
    elif reason in ("no API key configured", "HTTP 401", "HTTP 403"):
        text = "DeepSeek 密钥无效，重试没有用，需要检查服务器上的 .env。"
    elif reason == "HTTP 402":
        text = "DeepSeek 余额不足，充值后在 iPad 上点“Try again”。"
    elif reason.startswith(("HTTP ", "request failed")):
        text = "AI 服务暂时连不上或太忙，过几分钟在 iPad 上点“Try again”。"
    elif reason.startswith(("reply ", "empty reply", "unexpected reply")):
        text = "AI 的回复不完整，在 iPad 上再点一次“Try again”，一般就好。"
    elif reason == "no usable priority":
        text = ("AI 的点评和作文原文对不上。先发 /essay today 看看作文是不是完整："
                "完整就在 iPad 上点“Try again”，不完整就先别重试。")
    elif " " in reason:
        text = "AI 的回复不合格式，在 iPad 上再点一次“Try again”，一般就好。"
    else:
        text = "程序出错了，重试多半没用，需要查服务器日志。"
    return f"{text}（{reason}）"


def _pastes(minutes: list[dict], phase: str) -> int:
    return max((m["paste_attempts"] for m in minutes if m["phase"] == phase), default=0)


def _minutes_used(e: dict) -> int | None:
    if not e.get("submitted_at"):
        return None
    secs = (datetime.fromisoformat(e["submitted_at"]) -
            datetime.fromisoformat(e["started_at"])).total_seconds()
    return max(0, round(secs / 60))


def bursts(minutes: list[dict]) -> list[tuple[int, int]]:
    """(minute, words added) where the count jumped by more than BURST_WORDS."""
    rows = sorted((m for m in minutes if m["phase"] == "draft"), key=lambda m: m["minute"])
    out: list[tuple[int, int]] = []
    prev = 0
    for m in rows:
        if m["words"] - prev > BURST_WORDS:
            out.append((m["minute"], m["words"] - prev))
        prev = m["words"]
    return out


def same_text(e: dict) -> bool:
    """True when the handed-in revision has the same words as the draft."""
    return (e.get("revision_text") or "").split() == (e.get("draft_text") or "").split()


def _total(a: dict | None) -> str:
    t = a.get("total") if a else None
    return f"{t['score']}/{t['max_assessed']}" if t else "—"


def habit_lines(pieces: list[Piece], essay_id: int) -> list[str]:
    """One line per habit on the watch list before or after this piece."""
    i = next((k for k, p in enumerate(pieces) if p.essay_id == essay_id), None)
    if i is None:
        return []
    now, earlier = pieces[i], pieces[:i]
    before, after = profile(earlier), profile(pieces[:i + 1])
    watching = {w.habit: w for w in after.shown(now.genre)}
    lines = []
    for hid in [*watching, *(w.habit for w in before.shown(now.genre) if w.habit not in watching)]:
        if not now.tests(hid):
            lines.append(f"· {HABITS[hid].zh}：这篇没有对话，不计")
            continue
        prev = next((p for p in reversed(earlier) if p.tests(hid)), None)
        n = now.counts.get(hid, 0)
        line = f"· {HABITS[hid].zh}：" + (
            f"上篇 {prev.counts.get(hid, 0)} 处 → 本篇 {n} 处" if prev else f"本篇 {n} 处")
        if after.retired.get(hid) == essay_id:
            line += f"，🎉 连续 {CLEAN_TO_RETIRE} 篇做到，从清单划掉"
        elif hid in watching:
            w = watching[hid]
            line += ("，新上清单" if w.joined == essay_id else
                     f"，连续做到 {w.streak}/{CLEAN_TO_RETIRE} 篇")
        lines.append(line)
    if lines:
        prev_words = f"，上篇 {earlier[-1].words} 词" if earlier else ""
        lines.insert(0, f"错误追踪（只看初稿；本篇 {now.words} 词{prev_words}）：")
    return lines


def habits_overview(pieces: list[Piece], last: int = 6) -> str:
    """The watch list with the count in each recent piece, for /habits."""
    if not pieces:
        return "还没有错误记录，写完一篇后再看。"
    p = profile(pieces)
    recent = pieces[-last:]
    lines = [f"检查单（最近 {len(recent)} 篇初稿，每篇几处，左旧右新）"]
    for w in p.watching:
        cells = " ".join(str(x.counts.get(w.habit, 0)) if x.tests(w.habit) else "–" for x in recent)
        mark = "▶" if w in p.shown("narrative") + p.shown("persuasive") else "·"
        lines.append(f"{mark} {HABITS[w.habit].zh}：{cells}（连续做到 {w.streak}/{CLEAN_TO_RETIRE}）")
    if not p.watching:
        lines.append("目前没有需要盯的毛病。")
    if p.retired:
        lines.append("已划掉：" + "、".join(HABITS[h].zh for h in p.retired))
    lines.append("篇幅：" + " ".join(f"{x.words}词" for x in recent))
    lines.append("▶ 是孩子现在看到的目标（对话标点只在记叙文时显示）。连续 3 篇没再犯就划掉；拼写每百词不超过 1 处也算做到。")
    return "\n".join(lines)


def self_check_line(c: dict) -> str:
    changes = word_changes(c["before"], c["after"])
    line = f"交卷前自查：{c['seconds'] // 60} 分 {c['seconds'] % 60} 秒，" + (
        "改了 " + "；".join(changes) if changes else "没有改动")
    return line + (f"（自己抓到 {c['caught']} 处错误）" if c.get("caught") else "")


def _exercise_line(i: int, x: ExerciseSummary) -> str:
    state = {"done": "完成", "skipped": "跳过"}.get(x.status, "未完成")
    tail = f"（{state}，尝试 {x.attempts} 次，提示 {x.hint_level} 级）"
    kind = KIND_ZH.get(x.kind, x.kind)
    if x.habit:
        line = f"{i}. [{kind}] {HABITS[x.habit].zh}：{x.slips} 处，改掉 {x.slips - x.slips_left} 处"
        changes = word_changes(x.before, x.after)
        return line + ("：" + "；".join(changes) if changes else "") + tail
    line = f"{i}. [{kind}] {x.skill}：原句“{x.before or x.quote}”"
    if x.before:
        if x.after.split() != x.before.split():
            line += f" → 改成“{x.after}”"
    elif x.last_attempt:
        line += f" → 最后写成“{x.last_attempt}” {VERDICT_ZH.get(x.last_verdict or '', '')}"
    return line + tail


def essay_block(s: EssaySummary) -> str:
    e = s.essay
    lines = [f"《{e['title']}》{GENRE_ZH.get(e['genre'], e['genre'])} · 限时 {e['timer_min']} 分钟"]
    used = _minutes_used(e)
    how = {"manual": "手动交卷", "timeout": "到时自动交卷"}.get(e.get("submit_kind") or "", "")
    words = len((e.get("draft_text") or "").split())
    later = _pastes(s.minutes, "revision")
    lines.append(f"用时 {used if used is not None else '—'} 分钟（{how or '未交卷'}）· "
                 f"{words} 词 · 尝试粘贴 {_pastes(s.minutes, 'draft')} 次"
                 + (f"，修改时 {later} 次" if later else ""))
    for minute, added in bursts(s.minutes):
        lines.append(f"ℹ️ 第 {minute} 分钟字数增加 {added}，仅供参考，可以问问孩子。")
    if s.plan:
        lines.append("动笔前提纲：" + " ／ ".join(a or "（空）" for a in s.plan))
    if s.self_check:
        lines.append(self_check_line(s.self_check))
    lines.append(f"状态：{STATUS_ZH.get(e['status'], e['status'])}")
    if s.draft:
        score = f"得分：初稿 {_total(s.draft)}"
        if s.revision:
            score += f" → 修改稿 {_total(s.revision)}"
        lines.append(score + "（系统估分，非官方成绩）")
        samples = s.draft.get("samples") or []
        if len(samples) > 1:
            lines.append(f"初稿 {len(samples)} 次独立评分：{'、'.join(map(str, samples))}，逐项取中位数。"
                         "相差两三分多半是评分波动。")
        if s.revision and same_text(e):
            lines.append("ℹ️ 修改稿与初稿相同，没有改动；两次分数若有不同，只是评分波动。")
        before = {c["id"]: c["level"] for c in s.draft["criteria"]}
        after = {c["id"]: c["level"] for c in s.revision["criteria"]} if s.revision else {}
        parts = []
        for c in s.draft["criteria"]:
            cell = f"{c['label']} {'–' if before[c['id']] is None else before[c['id']]}"
            if s.revision:
                a = after.get(c["id"])
                cell += f"→{'–' if a is None else a}"
            parts.append(f"{cell}/{c['max']}")
        lines.append("各项：" + "；".join(parts))
        if s.draft.get("parent_summary"):
            lines.append(f"AI 小结：{s.draft['parent_summary']}")
        for f in s.draft.get("fact_flags") or []:
            lines.append(f"事实存疑：“{f['quote']}” — {f['comment']}")
    if s.move:
        name, shown, count, need = s.move
        lines.append(f"写作招式「{name}」：初稿{'做到了 ✅' if shown else '还没做到'}"
                     f"（累计 {count}/{need} 篇）")
    lines += s.habits
    if s.exercises:
        lines.append("订正练习：")
        helps = 0
        for i, x in enumerate(s.exercises, 1):
            helps += x.hint_level
            lines.append(_exercise_line(i, x))
        lines.append(f"共看提示 {helps} 次（连错两次会自动给下一条）。")
    if s.errors and e.get("revision_submitted_at"):
        lines.append(f"初稿共找到 {s.errors[0]} 处规则类错误，订正后还剩 {s.errors[1]} 处。")
    if s.stars:
        lines.append(f"本篇得星 {sum(x['n'] for x in s.stars)} 颗：" + "；".join(
            f"{x['note']} +{x['n']}" for x in s.stars))
    return "\n".join(lines)


def daily(day_label: str, essays: list[EssaySummary], week_line: str) -> str | None:
    if not essays:
        return None
    blocks = [f"📝 写作日报 {day_label}", week_line]
    blocks += [essay_block(s) for s in essays]
    return "\n\n".join(blocks)
