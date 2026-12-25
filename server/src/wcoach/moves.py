"""Writer's moves: one thinking skill at a time, tracked across pieces like a habit.

Each genre has a short fixed ladder. The marker says, with a quote, whether a first draft
shows each move; the child works on the first one not yet mastered, and it counts as
mastered after MASTER_AT drafts that show it. Fixed moves are what make pieces comparable.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from wcoach.store import Store

MASTER_AT = 3


@dataclass(frozen=True)
class Move:
    id: str
    label: str       # for the child
    zh: str          # for the parent
    looks_like: str  # for the marker
    tip: str         # for the child, before writing
    weak: str        # example on an unrelated topic
    strong: str


MOVES: dict[str, tuple[Move, ...]] = {
    "persuasive": (
        Move("explain_why", "explain why it matters", "把理由讲透",
             "after giving a reason, the writer explains how or why it leads to something the "
             "reader cares about, in a sentence of its own beyond the reason and an example",
             "After each reason, add a sentence that starts “This matters because…” or "
             "“That means…”.",
             "Dogs need walks. For example, you can walk them in the park.",
             "Dogs need walks. That means their owners get fresh air and exercise every day, "
             "so the whole family stays healthier."),
        Move("speak_to_reader", "speak to your reader", "直接对读者说话",
             "the writer addresses the reader named in the task directly (you, your, or their "
             "title) and asks them to do something",
             "Write to the person in the task. Use “you”, and finish by asking them to do "
             "something.",
             "In conclusion, parks are good.",
             "So, Mayor, please keep our park open. You will see families using it every "
             "single day."),
        Move("persuasive_device", "use a persuading trick", "使用说服手法",
             "at least one deliberate persuasive device: a rhetorical question, an “imagine…” "
             "scene, a strong emotive appeal, or a short punchy sentence for effect",
             "Try one: a question the reader answers in their head, or “Imagine…” to put them "
             "in the scene.",
             "Litter is bad for the beach.",
             "Imagine stepping onto the sand and cutting your foot on a broken bottle. Would "
             "you come back?"),
        Move("other_side", "answer the other side", "回应反方或第三个理由",
             "the writer gives a third distinct reason, or names what someone who disagrees "
             "would say and answers it",
             "Add a third reason, or write “Some people say… but…” and answer them.",
             "Firstly, it is fun. Secondly, it is healthy.",
             "Some people say sport takes time away from study, but children who move more "
             "concentrate better in class."),
    ),
    "narrative": (
        Move("slow_the_big_moment", "slow down the big moment", "放慢高潮",
             "the most exciting or important moment is told over at least three sentences "
             "that show what the character does, thinks or feels, not summed up in one",
             "Find your most exciting moment. Give it at least three sentences: what the "
             "character does, thinks and feels.",
             "Then she caught the thief and everything was fine.",
             "Her fingers shook as she reached for the door. What if he heard her? She held "
             "her breath, counted to three, and pushed."),
        Move("show_feelings", "show feelings, don't name them", "用动作表现感受",
             "a feeling is shown through the character's body, actions or words instead of "
             "being named (for example hands shaking, not “he was scared”)",
             "Don't write “he was scared”. Show what his body does or what he says.",
             "Tom was very angry.",
             "Tom slammed his bag on the floor and kicked it under the desk."),
        Move("ending_that_lands", "an ending that lands", "有分量的结尾",
             "the ending solves the story's problem through something a character does, and "
             "shows how the character feels or has changed",
             "Let your character solve the problem by doing something, then show how they "
             "feel or what they learned.",
             "Then everything was back to normal.",
             "Mia handed the map back. She never did find the treasure, but she had found "
             "something better: a friend who would search with her."),
    ),
    "information": (
        Move("explain_how", "explain how or why", "解释原理",
             "the writer explains how or why something works or happens, with a cause and its "
             "effect, not only what it is",
             "Don't only say what it is. Add “This works because…” or “This happens when…”.",
             "Volcanoes erupt and lava comes out.",
             "Volcanoes erupt when melted rock deep underground builds up so much pressure "
             "that it bursts through the surface."),
        Move("answer_every_part", "answer every part of the task", "覆盖题目的每个要求",
             "every part the task prompt asks for gets at least a few sentences of its own",
             "Count the things the task asks for. Give each one its own paragraph.",
             "(A task asks what owls eat, where they live and how they hunt; the report only "
             "says what they eat.)",
             "(One paragraph for what owls eat, one for where they live, one for how they "
             "hunt.)"),
        Move("exact_facts", "use exact facts", "用具体事实",
             "at least two specific facts: numbers, names, measurements or technical words "
             "used correctly",
             "Swap “a lot”, “very big” and “a long time ago” for numbers, names and the real "
             "words.",
             "Whales are very big and eat a lot.",
             "A blue whale can grow to 30 metres and eats about four tonnes of krill a day."),
    ),
}
BY_ID: dict[str, Move] = {m.id: m for ms in MOVES.values() for m in ms}

# Planning questions, answered in a few words before the first sentence is written.
PLAN: dict[str, tuple[str, ...]] = {
    "persuasive": ("Who am I writing to, and what do I want them to do?",
                   "Reason 1, and why it matters",
                   "Reason 2, and why it matters",
                   "Reason 3, or what someone who disagrees would say"),
    "narrative": ("Who is in it, and where?",
                  "What is the problem?",
                  "The most exciting moment (slow down here)",
                  "How does it end, and how does the character feel?"),
    "information": ("What is it? (my opening)",
                    "Part 1: facts I know",
                    "Part 2: facts I know",
                    "How or why does it work?"),
}
MAX_PLAN_CHARS = 300


def clean_plan(genre: str, fields: object) -> list[str]:
    """One short answer per planning question, or ValueError."""
    if not isinstance(fields, list) or len(fields) != len(PLAN[genre]) or not all(
            isinstance(f, str) for f in fields):
        raise ValueError("plan needs one answer per question")
    return [" ".join(f.split())[:MAX_PLAN_CHARS] for f in fields]


@dataclass
class Ladder:
    """Where the child stands on one genre's moves."""
    active: Move | None
    count: int = 0                                          # drafts showing the active move
    mastered: dict[str, int] = field(default_factory=dict)  # move id -> essay that did it


def ladder(genre: str, drafts: list[tuple[int, set[str]]]) -> Ladder:
    """Replay (essay id, moves shown) in order. Only the move being worked on counts, so a
    move cannot be mastered by accident before the child has been asked for it."""
    todo = list(MOVES[genre])
    state = Ladder(todo[0])
    for essay_id, shown in drafts:
        if state.active is None:
            break
        if state.active.id in shown:
            state.count += 1
            if state.count >= MASTER_AT:
                state.mastered[state.active.id] = essay_id
                todo.pop(0)
                state.active, state.count = (todo[0] if todo else None), 0
    return state


class MoveBook:
    def __init__(self, store: Store) -> None:
        self.store = store

    def drafts(self, genre: str, *, before: int | None = None,
               through: int | None = None) -> list[tuple[int, set[str]]]:
        out = []
        for r in self.store.all(
                "SELECT a.essay_id, a.result_json FROM assessments a JOIN essays e "
                "ON e.id = a.essay_id WHERE a.version = 'draft' AND e.genre = ? "
                "ORDER BY a.essay_id", (genre,)):
            if (before is not None and r["essay_id"] >= before) or (
                    through is not None and r["essay_id"] > through):
                continue
            moves = json.loads(r["result_json"]).get("moves")
            if moves is not None:  # pieces marked before moves existed say nothing
                out.append((r["essay_id"], {m["id"] for m in moves if m.get("shown")}))
        return out

    def ladder(self, genre: str, *, before: int | None = None,
               through: int | None = None) -> Ladder:
        return ladder(genre, self.drafts(genre, before=before, through=through))

    def goal(self, genre: str, before: int | None = None) -> dict | None:
        """The move to aim for in the next piece of this genre, for the child."""
        state = self.ladder(genre, before=before)
        m = state.active
        if m is None:
            return None
        return {"id": m.id, "label": m.label, "tip": m.tip, "weak": m.weak,
                "strong": m.strong, "count": state.count, "need": MASTER_AT}
