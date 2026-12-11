"""Draft new NAPLAN-style topics with the model; prints YAML for a parent to review.

Usage: uv run python scripts/gen_topics.py narrative=20 persuasive=25 information=15 > draft.yaml
Ids continue after the highest existing id per genre in topics/topics.yaml.
"""
from __future__ import annotations

import asyncio
import json
import sys

import httpx
import yaml

from wcoach import config
from wcoach.llm import DeepSeekProvider
from wcoach.writing import load_bank

PREFIX = {"narrative": "n", "persuasive": "p", "information": "i"}
GUIDE = {
    "narrative": "a story stimulus: a situation, object or opening idea, then 'Think about:' "
                 "with character, setting, a problem and how it is resolved",
    "persuasive": "a debatable statement relevant to Australian 10-year-olds (school, family, "
                  "community, environment, technology), asking the writer to agree or disagree "
                  "and persuade a named audience with reasons and examples",
    "information": "a factual topic a Year 5 student could explain from general knowledge "
                   "(animals, places, inventions, how things work, sport), naming 2-3 aspects "
                   "to explain",
}

SYSTEM = """You write writing-test prompts for Australian primary students (Year 4-6), in the
style of NAPLAN writing stimuli: short, clear, open enough for different responses, with a few
guiding points. Use Australian English. Avoid violence, scary content, death, religion,
politics, money worries, family break-up and anything that asks about the child's personal or
family details. Each prompt is 2-4 short lines. Return JSON only."""


async def main(argv: list[str]) -> int:
    want = {k: int(v) for k, v in (a.split("=") for a in argv)}
    s = config.load()
    bank = load_bank(s.topics_file)
    existing_titles = [t.title for t in bank]
    out = []
    async with httpx.AsyncClient() as http:
        provider = DeepSeekProvider(s.llm_api_key, s.llm.base_url, http)
        for genre, n in want.items():
            start = 1 + max((int(t.id.split("-")[1]) for t in bank if t.genre == genre),
                            default=0)
            user = json.dumps({
                "genre": genre, "count": n, "style": GUIDE[genre],
                "avoid_titles": existing_titles,
                "reply_shape": {"topics": [{"title": "...", "prompt": "..."}]},
            })
            raw = await provider.complete_json(SYSTEM, user, model=s.llm.assess_model,
                                               timeout=300)
            for k, t in enumerate(raw.get("topics", [])[:n]):
                out.append({"id": f"{PREFIX[genre]}-{start + k:03d}", "genre": genre,
                            "title": str(t["title"]).strip(),
                            "prompt": str(t["prompt"]).strip() + "\n"})
    sys.stdout.buffer.write(yaml.safe_dump({"topics": out}, allow_unicode=True,
                                           sort_keys=False, width=100).encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
