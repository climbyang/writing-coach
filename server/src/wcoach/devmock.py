"""Canned model replies for running the whole app offline (wcoach run --mock).

Replies quote the essay itself, so they pass the same validation as real ones.
"""
from __future__ import annotations

import json
import re

from wcoach.moves import MOVES
from wcoach.rubric import CRITERIA


def _sentences(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    return parts or [text.strip() or "."]


def reply(system: str, user: str) -> dict:
    payload = json.loads(user)
    mode = payload.get("mode")
    if mode == "scan":
        # Every sentence's first word is reported as a spelling slip.
        words = [s.split()[0] for s in _sentences(payload["essay"]) if s.split()]
        return {"errors": [{"habit": "spelling", "quote": w, "fix": w + "x"} for w in words]}
    if mode == "open":
        ex = payload["exercise"]
        return {"intro": "Great effort! 🌟 Let's make one part even better.",
                "task": f"Look at “{ex['quote']}”. Rewrite it so it is clearer.",
                "starter": "This matters because...",
                "hints": ["What is the main idea here?", "Try adding a reason with 'because'.",
                          "Example about pets: 'Dogs need walks because exercise keeps them healthy.'"]}
    if mode == "check":
        long_enough = len(payload["attempt"].split()) >= 6
        return {"verdict": "correct" if long_enough else "try_again",
                "feedback": "Nice work! ✅" if long_enough else "Good start — add a little more.",
                "next_prompt": "" if long_enough else "Can you explain why?"}
    essay = payload["essay"]
    sents = _sentences(essay)
    first, last = sents[0], sents[-1]
    return {
        "criteria": [{"id": c.id, "level": max(1, c.max // 2),
                      "evidence": [{"quote": first}], "reason": "Mock rating."}
                     for c in CRITERIA[payload["genre"]]],
        "strengths": [{"quote": first, "comment": "A clear opening."},
                      {"quote": last, "comment": "You finished your thought."}],
        "priorities": [
            {"skill": "sentence_boundaries", "kind": "mechanical", "quote": first,
             "why": "Check where this sentence starts and ends.", "goal": "Punctuate sentences."},
            {"skill": "explaining_why", "kind": "thinking", "quote": last,
             "why": "Tell the reader why this matters.", "goal": "Explain with 'because'."}],
        "fact_flags": [],
        "moves": [{"id": m.id, "shown": "because" in last and i == 0,
                   "quote": last if "because" in last and i == 0 else ""}
                  for i, m in enumerate(MOVES[payload["genre"]])],
        "summary": "A solid start. Next, explain your ideas a bit more.",
        "parent_summary": "（模拟点评）结构完整，需要加强解释。",
    }
