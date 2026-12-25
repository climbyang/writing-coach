"""Stars, trophies and reward cards.

Stars are given only for things the program can verify in the child's own work: planning,
catching slips before handing in, keeping a goal in a first draft, finishing. Never for the
score, which wobbles by a few points between markings, and never for length.

Every `step` stars the parent gets a ready-made prompt for a picture generator; the card
they make from it names the treat, and the child trades the card in with them.
"""
from __future__ import annotations

from datetime import datetime
from typing import Awaitable, Callable

from wcoach.habits import HABITS, HabitBook, profile
from wcoach.moves import BY_ID, MOVES, MoveBook
from wcoach.rubric import GENRES
from wcoach.store import Store
from wcoach.words import WordBook
from wcoach.writing import WritingService, iso

FINISH = 2
PLAN = 1
CAUGHT_MAX = 3
GOAL_KEPT = 1
TROPHY = 5
MOVE_SHOWN = 2
MOVE_MASTERED = 5
WARMUP = 1
WORD_LEARNED = 1
WEEK_DONE = 5

DEFAULT_STEP = 50
DEFAULT_TREAT = "1 hour of free time (iPad games or TV)"
MAX_TREAT_CHARS = 120
THEMES = ("a friendly dragon guarding a pile of books", "an astronaut planting a flag on a "
          "planet made of paper", "a fox explorer with a map and a quill pen",
          "a robot librarian holding a glowing pencil", "a pirate ship sailing on a sea of ink",
          "a wizard owl casting a spell of floating letters",
          "a mountain climber reaching a summit shaped like a pencil tip",
          "a deep-sea submarine discovering a treasure chest of words")

Notify = Callable[[str], Awaitable[None]]


def card_prompt(number: int, stars: int, treat: str, badges: list[str]) -> str:
    """Text for an image generator. Nothing personal goes into it."""
    theme = THEMES[(number - 1) % len(THEMES)]
    badge = f" Along the bottom, small badge icons labelled: {', '.join(badges[:3])}." \
        if badges else ""
    return (f"A collectible reward card in portrait trading-card layout for a young writer. "
            f"Illustration: {theme}. Bright, friendly storybook style for a 10-year-old, "
            f"bold clean lettering, gold star border. Large title at the top: “{stars} STARS”. "
            f"Ribbon banner across the middle: “Reward: {treat}”. Small text in a corner: "
            f"“Writing Coach card #{number}”.{badge} No real people, no brand characters, "
            f"no other text.")


class Rewards:
    def __init__(self, store: Store, writing: WritingService, habits: HabitBook,
                 moves: MoveBook, words: WordBook, notify: Notify,
                 clock: Callable[[], datetime]) -> None:
        self.store = store
        self.writing = writing
        self.habits = habits
        self.moves = moves
        self.words = words
        self.notify = notify
        self.clock = clock

    # ---- settings -----------------------------------------------------------------------

    def plan(self) -> tuple[int, str]:
        """(stars per card, the treat a card stands for). A step of 0 turns cards off."""
        s = self.store.get_setting("reward") or {}
        return int(s.get("step", DEFAULT_STEP)), str(s.get("treat", DEFAULT_TREAT))

    def set_plan(self, step: int, treat: str | None = None) -> None:
        if step != 0 and not 5 <= step <= 1000:
            raise ValueError("stars per card must be 5-1000, or 0 for off")
        self.store.set_setting("reward", {
            "step": step, "treat": (treat or self.plan()[1]).strip()[:MAX_TREAT_CHARS]})

    # ---- ledger -------------------------------------------------------------------------

    def give(self, kind: str, ref: object, n: int, note: str) -> bool:
        """Each (kind, ref) pays once, so replaying an essay never pays twice."""
        if n <= 0:
            return False
        return self.store.exec(
            "INSERT OR IGNORE INTO stars(kind, ref, n, note, created_at) VALUES(?, ?, ?, ?, ?)",
            (kind, str(ref), n, note, iso(self.clock()))).rowcount > 0

    def total(self) -> int:
        return self.store.one("SELECT COALESCE(SUM(n), 0) AS t FROM stars")["t"]

    def for_essay(self, essay_id: int) -> list[dict]:
        return [{"n": r["n"], "note": r["note"]} for r in self.store.all(
            "SELECT n, note FROM stars WHERE ref = ? OR ref LIKE ? ORDER BY id",
            (str(essay_id), f"{essay_id}:%"))]

    def since(self, start_iso: str) -> int:
        return self.store.one("SELECT COALESCE(SUM(n), 0) AS t FROM stars WHERE created_at >= ?",
                              (start_iso,))["t"]

    # ---- earning ------------------------------------------------------------------------

    def essay(self, essay_id: int) -> None:
        """Pay whatever this essay has earned so far. Safe to call at every stage."""
        if essay_id <= int(self.store.get_setting("stars_after_essay") or 0):
            return
        e = self.writing.essay(essay_id)
        if self.store.one("SELECT 1 FROM essay_plans WHERE essay_id = ?", (essay_id,)):
            self.give("plan", essay_id, PLAN, "Planned before writing")
        sc = self.store.one("SELECT caught FROM self_checks WHERE essay_id = ?", (essay_id,))
        if sc and sc["caught"]:
            n = sc["caught"]
            self.give("caught", essay_id, min(n, CAUGHT_MAX),
                      f"Caught {n} slip{'' if n == 1 else 's'} yourself")
        self._goals(e)
        self._move(e)
        if e["status"] == "done":
            self.give("finish", essay_id, FINISH, f"Finished “{e['title']}”")
            self._week(e["week_start"])

    def _goals(self, e: dict) -> None:
        pieces = self.habits.pieces(through=e["id"])
        if not pieces or pieces[-1].essay_id != e["id"]:
            return  # not scanned
        now = pieces[-1]
        for hid in self.habits.shown_habits(e["genre"], before=e["id"]):
            if now.tests(hid) and now.clean(hid):
                self.give("goal", f"{e['id']}:{hid}", GOAL_KEPT,
                          f"Goal kept: {HABITS[hid].label}")
        for hid, at in profile(pieces).retired.items():
            if at == e["id"]:
                self.give("trophy", f"{e['id']}:{hid}", TROPHY, f"Trophy: {HABITS[hid].label}")

    def _move(self, e: dict) -> None:
        before = self.moves.ladder(e["genre"], before=e["id"])
        drafts = self.moves.drafts(e["genre"], through=e["id"])
        if before.active is None or not drafts or drafts[-1][0] != e["id"]:
            return
        m = before.active
        if m.id in drafts[-1][1]:
            self.give("move", e["id"], MOVE_SHOWN, f"Writer's move: {m.label}")
        if self.moves.ladder(e["genre"], through=e["id"]).mastered.get(m.id) == e["id"]:
            self.give("move_trophy", f"{e['id']}:{m.id}", MOVE_MASTERED, f"Trophy: {m.label}")

    def _week(self, week_start: str) -> None:
        quota = self.writing.quota()
        rows = self.store.all("SELECT genre, status FROM essays WHERE week_start = ?",
                              (week_start,))
        done = {g: sum(1 for r in rows if r["genre"] == g and r["status"] == "done")
                for g in GENRES}
        if any(quota.values()) and all(done[g] >= quota[g] for g in GENRES):
            self.give("week", week_start, WEEK_DONE, "A whole week of writing done")

    def warmup(self, learned: list[str]) -> None:
        self.give("warmup", self.writing.local_date().isoformat(), WARMUP, "Spelling warm-up")
        self.words_learned(learned)

    def words_learned(self, words: list[str]) -> None:
        for w in words:
            self.give("word", w, WORD_LEARNED, f"Word learned: {w}")

    def backfill(self) -> None:
        """Pay finished pieces anything they are still owed."""
        for r in self.store.all("SELECT id FROM essays WHERE status = 'done' ORDER BY id"):
            self.essay(r["id"])

    def restart(self) -> None:
        """Start counting again from one starter star. Trophies stay: they come from the writing."""
        last = self.store.one("SELECT COALESCE(MAX(id), 0) AS m FROM essays")["m"]
        self.store.exec("DELETE FROM stars")
        self.store.exec("DELETE FROM reward_cards")
        self.store.set_setting("stars_after_essay", last)
        self.give("starter", self.writing.local_date().isoformat(), 1,
                  "Your starter star 🌟 for all the writing so far")

    # ---- trophies and cards -------------------------------------------------------------

    def trophies(self) -> list[dict]:
        out = [{"label": HABITS[h].label, "zh": HABITS[h].zh, "kind": "habit"}
               for h in profile(self.habits.pieces()).retired]
        for g in GENRES:
            out += [{"label": BY_ID[m].label, "zh": BY_ID[m].zh, "kind": "move"}
                    for m in self.moves.ladder(g).mastered]
        return out

    def _last_card(self) -> dict | None:
        r = self.store.one("SELECT * FROM reward_cards ORDER BY id DESC LIMIT 1")
        return dict(r) if r else None

    def next_card_at(self) -> int | None:
        step, _ = self.plan()
        if step == 0:
            return None
        last = self._last_card()
        return (last["stars_at"] if last else 0) + step

    async def issue_cards(self) -> int:
        """Tell the parent about each card now due. Returns how many."""
        while (due := self.next_card_at()) is not None and self.total() >= due:
            _, treat = self.plan()
            self.store.exec("INSERT INTO reward_cards(stars_at, reward, created_at) "
                            "VALUES(?, ?, ?)", (due, treat, iso(self.clock())))
        issued = 0
        trophies = self.trophies()
        for card in self.store.all("SELECT * FROM reward_cards WHERE sent_at IS NULL ORDER BY id"):
            due, treat = card["stars_at"], card["reward"]
            number = self.store.one("SELECT COUNT(*) AS c FROM reward_cards WHERE id <= ?",
                                    (card["id"],))["c"]
            lines = [f"🎁 孩子攒到 {due} 颗星，该发第 {number} 张奖励卡了！",
                     f"卡片可兑换：{treat}（孩子拿卡找你兑换）"]
            if trophies:
                lines.append("已拿到的奖杯：" + "、".join(t["zh"] for t in trophies))
            lines += ["", "生图 prompt（直接复制给生图 AI）：",
                      card_prompt(number, due, treat, [t["label"] for t in trophies[::-1]])]
            if await self.notify("\n".join(lines)) is False:
                break
            self.store.exec("UPDATE reward_cards SET sent_at = ? WHERE id = ?",
                            (iso(self.clock()), card["id"]))
            issued += 1
        return issued

    # ---- views --------------------------------------------------------------------------

    def summary(self) -> dict:
        step, treat = self.plan()
        cards = self.words.cards()
        ladders = []
        for g in GENRES:
            goal = self.moves.goal(g)
            if goal:
                ladders.append({"genre": g, **goal})
        return {
            "stars": self.total(), "next_card_at": self.next_card_at(),
            "treat": treat if step else "",
            "cards": [{"stars_at": r["stars_at"], "reward": r["reward"]} for r in self.store.all(
                "SELECT stars_at, reward FROM reward_cards ORDER BY id")],
            "trophies": [{"label": t["label"], "kind": t["kind"]} for t in self.trophies()],
            "goals": [{"label": HABITS[w.habit].label, "streak": w.streak}
                      for w in profile(self.habits.pieces()).watching],
            "moves": ladders,
            "words": {"learned": [c["word"] for c in cards if c["mastered"]],
                      "learning": [{"word": c["word"], "streak": c["streak"]}
                                   for c in cards if not c["mastered"]]},
            "recent": [{"n": r["n"], "note": r["note"]} for r in self.store.all(
                "SELECT n, note FROM stars ORDER BY id DESC LIMIT 12")],
            "notes": [{"quote": r["quote"], "comment": r["comment"]} for r in self.store.all(
                "SELECT quote, comment FROM reader_notes ORDER BY id DESC LIMIT 20")],
        }

    def status_zh(self) -> str:
        step, treat = self.plan()
        total, due = self.total(), self.next_card_at()
        lines = [f"⭐ 累计 {total} 颗星"]
        lines.append(f"每 {step} 颗一张奖励卡（{treat}），下一张在 {due} 颗，还差 {max(0, due - total)} 颗"
                     if due is not None else "奖励卡已关闭")
        n = self.store.one("SELECT COUNT(*) AS c FROM reward_cards")["c"]
        lines.append(f"已发卡 {n} 张")
        trophies = self.trophies()
        if trophies:
            lines.append("奖杯：" + "、".join(t["zh"] for t in trophies))
        recent = self.store.all("SELECT n, note FROM stars ORDER BY id DESC LIMIT 8")
        if recent:
            lines.append("最近得星：")
            lines += [f"  +{r['n']} {r['note']}" for r in recent]
        return "\n".join(lines)
