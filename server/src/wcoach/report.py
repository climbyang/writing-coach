"""Parent-facing report text (Chinese), built from already-loaded data. Pure functions."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

GENRE_ZH = {"narrative": "记叙文", "persuasive": "议论文", "information": "说明文"}
KIND_ZH = {"mechanical": "规则", "thinking": "思考"}
STATUS_ZH = {"writing": "还在写", "assessing": "等待点评", "assess_failed": "点评失败待重试",
             "coaching": "订正练习中", "revising": "改写中", "reassessing": "等待重评",
             "reassess_failed": "重评失败待重试", "done": "已完成"}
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


@dataclass
class EssaySummary:
    essay: dict
    minutes: list[dict]
    draft: dict | None
    revision: dict | None
    exercises: list[ExerciseSummary] = field(default_factory=list)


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


def essay_block(s: EssaySummary) -> str:
    e = s.essay
    lines = [f"《{e['title']}》{GENRE_ZH.get(e['genre'], e['genre'])} · 限时 {e['timer_min']} 分钟"]
    used = _minutes_used(e)
    how = {"manual": "手动交卷", "timeout": "到时自动交卷"}.get(e.get("submit_kind") or "", "")
    words = len((e.get("draft_text") or "").split())
    pastes = max((m["paste_attempts"] for m in s.minutes if m["phase"] == "draft"), default=0)
    lines.append(f"用时 {used if used is not None else '—'} 分钟（{how or '未交卷'}）· "
                 f"{words} 词 · 尝试粘贴 {pastes} 次")
    for minute, added in bursts(s.minutes):
        lines.append(f"ℹ️ 第 {minute} 分钟字数增加 {added}，仅供参考，可以问问孩子。")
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
    if s.exercises:
        lines.append("订正练习：")
        helps = 0
        for i, x in enumerate(s.exercises, 1):
            helps += x.hint_level
            state = {"done": "完成", "skipped": "跳过"}.get(x.status, "未完成")
            line = (f"{i}. [{KIND_ZH.get(x.kind, x.kind)}] {x.skill}：原句“{x.quote}”")
            if x.last_attempt:
                line += f" → 最后写成“{x.last_attempt}” {VERDICT_ZH.get(x.last_verdict or '', '')}"
            line += f"（{state}，尝试 {x.attempts} 次，提示 {x.hint_level} 级）"
            lines.append(line)
        lines.append(f"共求助 {helps} 次。")
    return "\n".join(lines)


def daily(day_label: str, essays: list[EssaySummary], week_line: str) -> str | None:
    if not essays:
        return None
    blocks = [f"📝 写作日报 {day_label}", week_line]
    blocks += [essay_block(s) for s in essays]
    return "\n\n".join(blocks)
