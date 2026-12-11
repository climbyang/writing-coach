"""Manual check: run assessment + exercise openings + one attempt per exercise with the real
model on local sample essays, printing what the child would see and the latency.

Usage: uv run python scripts/try_flow.py <samples.txt> [max_essays]
Uses an in-memory database; nothing is kept.
"""
from __future__ import annotations

import asyncio
import random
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

sys.path.insert(0, str(Path(__file__).parent))
from try_assess import parse  # noqa: E402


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
                attempt = ex["quote"]  # a lazy attempt: copy the original back
                t1 = time.monotonic()
                r = await flow.attempt(ex["id"], attempt, 1)
                last = r["history"][-1]
                print(f"   lazy attempt -> {last['verdict']} ({time.monotonic() - t1:.1f}s): "
                      f"{last['feedback']} | {last['next_prompt']}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
