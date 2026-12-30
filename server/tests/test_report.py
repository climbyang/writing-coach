import pytest

from wcoach.report import EssaySummary, ExerciseSummary, bursts, daily, failure_zh

ESSAY = {"id": 1, "title": "Pets at School", "genre": "persuasive", "timer_min": 42,
         "started_at": "2027-02-10T00:00:00+00:00", "submitted_at": "2027-02-10T00:31:00+00:00",
         "submit_kind": "manual", "status": "done", "draft_text": "one two three four"}


def assessment(level):
    return {"criteria": [{"id": "audience", "label": "Audience", "max": 6, "level": level},
                         {"id": "spelling", "label": "Spelling", "max": 6, "level": None}],
            "total": {"score": level, "max_assessed": 6, "max_full": 12},
            "parent_summary": "结构清楚。", "fact_flags": []}


def summary(**over):
    base = dict(essay=ESSAY, minutes=[{"phase": "draft", "minute": 1, "words": 20,
                                       "paste_attempts": 1, "paste_chars": 30}],
                draft=assessment(2), revision=assessment(4),
                exercises=[ExerciseSummary("mechanical", "subject_verb_agreement",
                                           "they is loyal", "done", 2, 1,
                                           "they are loyal", "correct")])
    base.update(over)
    return EssaySummary(**base)


def test_daily_report_none_when_no_essay():
    assert daily("2027-02-10", [], "本周：") is None


def test_daily_report_contains_scores_and_before_after():
    text = daily("2027-02-10", [summary()], "本周：议论文 1/2")
    assert "《Pets at School》议论文" in text
    assert "用时 31 分钟（手动交卷）" in text
    assert "尝试粘贴 1 次" in text
    assert "初稿 2/6 → 修改稿 4/6" in text
    assert "Audience 2→4/6" in text and "Spelling –→–/6" in text
    assert "原句“they is loyal” → 最后写成“they are loyal” ✅" in text
    assert "非官方成绩" in text


def test_pasting_while_revising_is_reported():
    row = {"phase": "revision", "minute": 1, "words": 0, "paste_attempts": 2, "paste_chars": 9}
    assert "尝试粘贴 1 次，修改时 2 次" in daily("d", [summary(minutes=[*summary().minutes, row])], "")


@pytest.mark.parametrize("reason, says", [
    ("daily cap reached", "明天"), ("no API key configured", "密钥"), ("HTTP 401", "密钥"),
    ("HTTP 402", "充值"), ("HTTP 503", "几分钟"), ("request failed: ReadTimeout", "几分钟"),
    ("reply hit the token limit (32000)", "再点一次"), ("no usable priority", "/essay today"),
    ("KeyError", "日志"),
])
def test_failures_are_explained_in_chinese(reason, says):
    assert says in failure_zh(reason) and reason in failure_zh(reason)


def test_blank_piece_in_the_report():
    e = {**ESSAY, "status": "blank", "draft_text": ""}
    text = daily("d", [summary(essay=e, draft=None, revision=None, exercises=[])], "")
    assert "没有动笔" in text


def test_burst_flag_only_hint():
    minutes = [{"phase": "draft", "minute": m, "words": w, "paste_attempts": 0, "paste_chars": 0}
               for m, w in ((1, 20), (2, 45), (3, 140), (4, 150))]
    assert bursts(minutes) == [(3, 95)]
    text = daily("d", [summary(minutes=minutes)], "")
    assert "第 3 分钟字数增加 95，仅供参考" in text


def test_unfinished_essay_report():
    e = {**ESSAY, "status": "coaching", "submitted_at": None, "submit_kind": None}
    text = daily("d", [summary(essay=e, revision=None)], "")
    assert "订正练习中" in text and "未交卷" in text and "→ 修改稿" not in text


def test_report_shows_markings_and_unchanged_revision():
    e = {**ESSAY, "revision_text": "one two  three four"}
    text = daily("d", [summary(essay=e, draft={**assessment(2), "samples": [1, 2, 4]})], "")
    assert "初稿 3 次独立评分：1、2、4" in text
    assert "修改稿与初稿相同" in text
    assert "修改稿与初稿相同" not in daily("d", [summary()], "")
