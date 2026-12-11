"""Manual check: assess local sample essays with the real model and print timing/validation.

Usage: uv run python scripts/try_assess.py <samples.txt> [model ...]

The samples file holds essays separated by "====" rule lines, each header block carrying
the title and a 类型/type line. Output goes to the console only; nothing is stored.
"""
from __future__ import annotations

import asyncio
import re
import sys
import time
from pathlib import Path

import httpx

from wcoach import config
from wcoach.assess import AssessInvalid, build_request, validate
from wcoach.llm import DeepSeekProvider, LLMError
from wcoach.redact import redact, restore_obj

GENRE_WORDS = {"information": "information", "persuasive": "persuasive", "narrative": "narrative"}


def parse(path: Path) -> list[tuple[str, str, str]]:
    blocks = re.split(r"^=+\s*$", path.read_text(encoding="utf-8"), flags=re.M)
    essays = []
    for header, body in zip(blocks[1::2], blocks[2::2]):
        lines = [ln.strip() for ln in header.strip().splitlines() if ln.strip()]
        if not lines or "节选" in header or "excerpt" in header.lower():
            continue
        genre = next((g for w, g in GENRE_WORDS.items() if w in header.lower()), None)
        text = body.strip()
        if genre and len(text.split()) > 20:
            essays.append((re.sub(r"^\d+\.\s*", "", lines[0]), genre, text))
    return essays


async def main(argv: list[str]) -> int:
    s = config.load()
    path = Path(argv[0])
    models = argv[1:] or [s.llm.assess_model]
    async with httpx.AsyncClient() as http:
        provider = DeepSeekProvider(s.llm_api_key, s.llm.base_url, http)
        for title, genre, text in parse(path):
            red, mapping = redact(text, s.redact_names)
            system, user = build_request(genre, s.year_target, title, "", red)
            for model in models:
                t0 = time.monotonic()
                try:
                    raw = await provider.complete_json(system, user, model=model, timeout=300)
                    a = validate(restore_obj(raw, mapping), genre, text)
                except (LLMError, AssessInvalid) as exc:
                    print(f"[{model}] {title}: FAILED {exc} ({time.monotonic() - t0:.1f}s)")
                    continue
                t = a.total
                print(f"\n[{model}] {title} ({genre}, {len(text.split())} words) "
                      f"{time.monotonic() - t0:.1f}s total={t.score if t else None}/"
                      f"{t.max_assessed if t else '-'} invalid={a.invalid}")
                print("  levels:", {c.id: c.level for c in a.criteria})
                for p in a.priorities:
                    print(f"  - [{p.kind}] {p.skill}: «{p.quote}» — {p.why}")
                for f in a.fact_flags:
                    print(f"  ? fact: «{f.quote}» — {f.comment}")
                print("  parent:", a.parent_summary)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
