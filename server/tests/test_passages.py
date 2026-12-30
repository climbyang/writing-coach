import pytest

from wcoach.assess import Priority
from wcoach.passages import best_window, follow, sentences, whole_sentences, word_changes
from wcoach.plan import (gives_away, plan, remaining_targets, renew_targets, rule_view,
                          still_to_fix)
from wcoach.scan import Error, ScanInvalid, agree, has_speech, locate, still_there, validate_scan

TEXT = ('"Stop!" Shouted Leo. He run to the gate, it was shut.\n\n'
        "Later he run home. The dog barks and the cat hide. It cost 3.50 dollars")


def at(quote, k=0, text=TEXT):
    i = -1
    for _ in range(k + 1):
        i = text.index(quote, i + 1)
    return i, i + len(quote)


def err(habit, quote, k=0, text=TEXT, fix="x"):
    return Error(habit, quote, fix, *at(quote, k, text))


def test_sentences_cover_speech_numbers_and_unfinished_lines():
    assert [TEXT[s:e] for s, e in sentences(TEXT)] == [
        '"Stop!"', "Shouted Leo.", "He run to the gate, it was shut.", "Later he run home.",
        "The dog barks and the cat hide.", "It cost 3.50 dollars"]


def test_window_holds_most_targets_within_a_paragraph():
    targets = [at("He run"), at("he run"), at("cat hide")]
    s, e = best_window(TEXT, targets, [])
    assert TEXT[s:e] == "Later he run home. The dog barks and the cat hide."
    s, e = best_window(TEXT, targets, [(s, e)])
    assert TEXT[s:e] == "He run to the gate, it was shut."
    assert best_window(TEXT, targets, [(0, len(TEXT))]) is None


def test_window_is_limited_in_length_and_slips():
    text = " ".join(f"He run {i}." for i in range(60))
    targets = [at("He run", k, text) for k in range(60)]
    s, e = best_window(text, targets, [])
    assert sum(1 for t in targets if s <= t[0] and t[1] <= e) == 4


def replace_at(text, span, new):
    return text[:span[0]] + new + text[span[1]:]


def test_follow_moves_places_after_before_and_inside_an_edit():
    edited = at("He run to the gate, it was shut.")
    old, new = TEXT[slice(*edited)], "He ran up to the gate. It was shut."
    out = replace_at(TEXT, edited, new)
    for q in ('"Stop!"', "The dog barks and the cat hide."):
        s, e = follow(at(q), edited, old, new, out)
        assert out[s:e] == q
    s, e = follow(at("gate, it was"), edited, old, new, out)
    assert out[s:e] == new                       # both halves of the split sentence
    s, e = follow(edited, edited, old, "Gone.", replace_at(TEXT, edited, "Gone."))
    assert replace_at(TEXT, edited, "Gone.")[s:e] == "Gone."


def test_follow_keeps_one_sentence_inside_an_edited_paragraph():
    old = "The dog barks and the cat hide. It cost 3.50 dollars"
    new = "The dog barks and the cat hides. It cost 3.50 dollars"
    edited = at(old)
    out = replace_at(TEXT, edited, new)
    s, e = follow(at("It cost 3.50 dollars"), edited, old, new, out)
    assert out[s:e] == "It cost 3.50 dollars"


def test_locate_matches_whole_words_only():
    assert locate("musles and musle", "musle") == (11, 16)
    assert locate("together we go to it", "to") == (15, 17)
    assert locate("musles", "musle") is None


def test_scan_drops_what_it_cannot_trust():
    e = {"habit": "subject_verb_agreement", "quote": "he run", "fix": "he ran"}
    raw = {"errors": [e, {**e, "quote": "he runned"}, {**e, "habit": "style"},
                      {**e, "fix": "he  run"}, {**e, "quote": 4}, "x", e]}
    got = validate_scan(raw, TEXT)
    assert [(x.quote, x.start) for x in got] == [("he run", at("he run")[0])]
    with pytest.raises(ScanInvalid):
        validate_scan({"errors": "none"}, TEXT)


def test_repeated_errors_are_counted_separately():
    raw = {"errors": [{"habit": "spelling", "quote": "gaint", "fix": "giant"}] * 3}
    assert len(validate_scan(raw, "A gaint ate a gaint pie.")) == 2


def test_agreement_needs_most_scans():
    a, b = err("tense", "He run to"), err("tense", "He run")
    c = err("tense", "cat hide")
    assert agree([[a, c], [b], []]) == [b]      # the shorter quote of the pair
    assert agree([[a], []]) == []
    assert agree([[c, a]]) == [a, c]
    assert agree([[a], [err("spelling", "He run")], []]) == []


def test_still_there_and_speech():
    errors = [{"habit": "spelling", "quote": "gaint"}] * 2
    assert len(still_there("A giant ate a gaint pie.", errors)) == 1
    assert has_speech("“Hi,” said Mia.") and not has_speech("Don't.")


def pr(kind, skill, quote):
    return Priority(skill, kind, quote, *at(quote), "w", "g")


def test_plan_prefers_watched_habits_and_puts_thinking_last():
    errors = [err("tense", "He run"), err("tense", "he run"),
              err("subject_verb_agreement", "cat hide"), err("sentence_boundaries", "gate, it was")]
    ideas = [pr("thinking", "detail", "Later he run home."), pr("mechanical", "spelling", "shut")]
    got = plan(TEXT, ideas, errors, ["sentence_boundaries"])
    assert [p.skill for p in got] == ["sentence_boundaries", "tense", "detail"]
    spans = [p.span for p in got[:2]]
    assert spans[0][1] <= spans[1][0] or spans[1][1] <= spans[0][0]


def test_plan_without_errors_or_thinking_still_gives_something():
    assert [p.kind for p in plan(TEXT, [pr("mechanical", "spelling", "shut")], [], [])] == ["thinking"]


def test_rule_view_narrows_down_without_the_answer():
    targets = [{"quote": "musle", "fix": "muscle"}, {"quote": "averge", "fix": "average"}]
    passage = "Use your musle every day. The averge kid can."
    views = [rule_view("spelling", passage, targets, n) for n in range(4)]
    assert "2 places" in views[0]["task"] and views[0]["hints"] == []
    assert len(views[3]["hints"]) == 3 and "musle" in views[3]["hints"][2]
    assert "muscle" not in str(views) and "average" not in str(views)
    assert "1 place " in rule_view("spelling", passage.replace("musle", "muscle"), targets, 0)["task"]


def test_word_changes_are_short():
    assert word_changes("he run fast", "he runs very fast") == ["run→runs very"]
    assert word_changes("same text", "same  text") == []
    assert word_changes("a b c d e f g h i j k l", "1 b 2 d 3 f 4 h 5 j 6 l")[-1] == "等 6 处"


def test_whole_sentences():
    assert TEXT[slice(*whole_sentences(TEXT, *at("gate")))] == "He run to the gate, it was shut."


def test_spelled_out_answers_are_caught():
    assert gives_away("Say it in parts: En-vi-ron-ment.", ["environment"])
    assert gives_away("It is muscle!", ["average", "muscle"])
    assert not gives_away("Say the word in parts.", ["muscle", ""])
    assert "2 places still need" in still_to_fix(2)


def slip(quote: str, fix: str) -> dict:
    return {"quote": quote, "fix": fix}


def renewed(before: str, after: str, stored: list[dict], found: list[tuple] | None) -> list[str]:
    errors = None if found is None else [
        Error("spelling", q, f, after.index(q), after.index(q) + len(q)) for q, f in found]
    out = renew_targets(stored, before, after, errors)
    return [t["quote"] for t in remaining_targets(after, out)]


def test_slips_are_found_again_after_the_child_rewords():
    the = [slip("teh", "the"), slip("teh", "the")]
    before, after = "I saw teh cat and teh dog.", "I saw the cat and thhe dog."
    assert renewed(before, after, the, [("thhe", "the")]) == ["thhe"]
    assert renewed(before, after, the, None) == [after]          # scan failed: same place
    # a new slip made while fixing the old one
    assert renewed("I saw teh cat.", "I saw the cat yestarday.", the[:1],
                   [("yestarday", "yesterday")]) == ["yestarday"]
    # one slip reworded well, the other untouched
    two = [slip("freind", "friend"), slip("kat", "cat")]
    assert renewed("My freind saw a kat.", "My buddy saw a kat.", two, [("kat", "cat")]) == ["kat"]
    # nothing found although a slip was reworded: keep watching that place
    assert renewed("A freind came.", "A fraynd came.", two[:1], []) == ["A fraynd came."]
    assert renewed("A freind came.", "A friend came.", two[:1], []) == []
    # two slips in one sentence and no scan: the sentence is listed once
    assert renewed("My freind saw a kat.", "My frend saw a catt.", two, None) == [
        "My frend saw a catt."]


def test_mark_added_after_the_words_counts_as_fixed():
    t = [slip("said Tom", "said Tom.")]
    assert len(remaining_targets('"Hi," said Tom', t)) == 1
    assert remaining_targets('"Hi," said Tom.', t) == []
    assert len(remaining_targets('"Hi," said Tom. "Bye," said Tom', t * 2)) == 1
