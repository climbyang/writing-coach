"""Try the real model on your own sample essays before (or after) tuning the prompts.

Usage: uv run python scripts/try_flow.py <samples.txt> [max_essays]

The samples file holds essays separated by header blocks between "====" lines. The first
header line is the title; a header line naming the genre (narrative, persuasive or
information) sets the genre. Headers containing "excerpt" are skipped.

For each essay it runs assessment, prepares the exercises and sends one lazy answer per
exercise (a pointless sentence added), printing what the child would see and how
long each step took. It uses an in-memory database: nothing is stored.
"""
from __future__ import annotations

import asyncio
import random
import re
import sys
import time
from datetime import date
from pathlib import Path

import httpx

from wcoach import config
from wcoach.flow import Flow, FlowConfig
from wcoach.llm import DeepSeekProvider, UsageGuard
from wcoach.schedule import Topic
from wcoach.store import Store
from wcoach.writing import WritingService

GENRES = ("narrative", "persuasive", "information")


def parse(path: Path) -> list[tuple[str, str, str]]:
    blocks = re.split(r"^=+\s*$", path.read_text(encoding="utf-8"), flags=re.M)
    essays = []
    for header, body in zip(blocks[1::2], blocks[2::2]):
        lines = [ln.strip() for ln in header.strip().splitlines() if ln.strip()]
        if not lines or "excerpt" in header.lower():
            continue
        genre = next((g for g in GENRES if g in header.lower()), None)
        text = body.strip()
        if genre and len(text.split()) > 20:
            essays.append((re.sub(r"^\d+\.\s*", "", lines[0]), genre, text))
    return essays


async def notify(text: str) -> None:
    print("NOTIFY:", text)


async def main(argv: list[str]) -> int:
    s = config.load()
    essays = parse(Path(argv[0]))[: int(argv[1]) if len(argv) > 1 else 2]
    async with httpx.AsyncClient() as http:
        for title, genre, text in essays:
            store = Store(":memory:")
            w = WritingService(store, s.tz, default_quota={genre: 1}, default_timer_min=42,
                               default_daily_max=1, rng=random.Random(1))
            w.sync_topics([Topic("x-1", genre, title, "")])
            flow = Flow(store, w, DeepSeekProvider(s.llm_api_key, s.llm.base_url, http),
                        UsageGuard(store, 100, date.today), FlowConfig(
                            s.year_target, s.redact_names, s.llm.assess_model,
                            s.llm.coach_model), notify, w.clock)
            e = w.start("x-1")
            w.save_draft(e["id"], text, 0)
            w.submit(e["id"])
            t0 = time.monotonic()
            await flow.process(e["id"])
            v = flow.child_view(e["id"])
            print(f"\n===== {title} ({genre}) assess+open {time.monotonic() - t0:.1f}s "
                  f"status={v['essay']['status']}")
            if not v["draft"]:
                continue
            print("summary:", v["draft"]["summary"])
            print("facts:", [(f["quote"], f["comment"]) for f in v["draft"]["fact_flags"]])
            for ex in v["exercises"]:
                sh = ex["shown"]
                print(f"\n-- [{ex['kind']}] {ex['skill']}: «{ex['quote']}»")
                for k in ("intro", "example", "task", "starter"):
                    if sh.get(k):
                        print(f"   {k}: {sh[k]}")
                flow.hint(ex["id"])
                print("   hint1:", flow.exercise_view(ex["id"])["shown"]["hints"])
                # A lazy attempt: nothing fixed, one empty sentence added.
                attempt = flow.exercise_view(ex["id"])["passage"] + " It was good."
                t1 = time.monotonic()
                r = await flow.attempt(ex["id"], attempt, 1)
                last = r["history"][-1]
                print(f"   lazy attempt -> {last['verdict']} ({time.monotonic() - t1:.1f}s): "
                      f"{last['feedback']} | {last['next_prompt']}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
