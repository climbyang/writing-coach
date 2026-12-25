"""Recurring mechanical errors: the fixed list of habits, and the child's watch list.

A habit joins the watch list when it shows up in two of the last three pieces, and leaves
only after three pieces in a row without it: getting an exercise right is not the test,
the next independent piece is. Only first drafts count.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from wcoach.store import Store

MAX_WATCH = 3        # shown to the child at once
CLEAN_TO_RETIRE = 3
JOIN_WINDOW = 3      # joins when missed in JOIN_HITS of the last JOIN_WINDOW pieces
JOIN_HITS = 2
SPELLING_PER_100 = 1.0  # no one spells perfectly: this rate still counts as a clean piece
MAX_WORDS = 6


@dataclass(frozen=True)
class Habit:
    id: str
    label: str      # for the child
    zh: str         # for the parent
    covers: str     # for the model
    check: str      # self-check question, also the first hint
    rule: str
    wrong: str      # example on an unrelated topic
    right: str
    broad: bool = False  # a mixed bag, hard to check for: sharper habits go first


_ALL = (
    Habit("sentence_boundaries", "full stops between sentences", "断句（逗号连句、残句）",
          "two complete sentences joined by only a comma or nothing; or a fragment punctuated "
          "as a sentence. Not the commas inside direct speech, and not a complete sentence that "
          "begins with So, And or But",
          "Read each sentence aloud. When one complete idea ends, is there a full stop or a "
          "joining word?",
          "A comma can't join two complete sentences by itself. Use a full stop and a capital "
          "letter, or a joining word like “because”, “so” or “and”.",
          "The kite was stuck, we climbed the fence.",
          "The kite was stuck, so we climbed the fence."),
    Habit("subject_verb_agreement", "verbs that match", "主谓一致",
          "a verb that does not agree in number or person with its subject",
          "Find who or what is doing each action. Is it one or more than one? Does the verb "
          "match?",
          "One person or thing: “he runs”, “it doesn't”. More than one: “they run”, “they "
          "don't”.",
          "My cousins plays chess and the board don't fold.",
          "My cousins play chess and the board doesn't fold."),
    Habit("tense", "keeping the same tense", "时态一致",
          "a verb in the wrong tense, or a switch between past and present in narration. Not "
          "the tense inside direct speech",
          "Is your piece happening in the past or now? Check that every verb stays there.",
          "Choose past or present and stay with it.",
          "We packed the tent and walk to the car.",
          "We packed the tent and walked to the car."),
    Habit("capitals", "capital letters", "大小写",
          "a missing or wrong capital letter in a correctly spelled word, except after closing "
          "speech marks (that is speech_punctuation)",
          "Check the first letter of every sentence, every name, and the word “I”.",
          "Sentences, names, days, months and “I” start with a capital. Ordinary words don't.",
          "on friday my friend ravi and i played Football.",
          "On Friday my friend Ravi and I played football."),
    Habit("speech_punctuation", "punctuation around talking", "对话标点",
          "wrong punctuation or capitals where direct speech meets the words saying who "
          "spoke, or missing speech marks",
          "Find every “ ” in your writing. Look at the mark just before the closing one and at "
          "the first letter after it.",
          "Use a comma, not a full stop, before “said Mia”, and a small letter for “said”.",
          "“The bus is late.” Said Mia.",
          "“The bus is late,” said Mia."),
    Habit("apostrophes", "apostrophes", "撇号",
          "a missing, extra or misplaced apostrophe, including its/it's and your/you're",
          "Stop at every apostrophe and every word ending in s. Is something left out, or does "
          "something belong to someone?",
          "Use one for missing letters (“it is” → “it's”) or belonging (“the dog's bowl”). "
          "“Its” has none when it means belonging.",
          "The cat licked it's paw because its hungry.",
          "The cat licked its paw because it's hungry."),
    Habit("homophones", "sound-alike words", "同音词",
          "the wrong word of a sound-alike or look-alike set: to/too/two, there/their/they're, "
          "than/then, of/off. Not your/you're or its/it's",
          "Stop at to, too, there, their, than and then. Is it the one you mean?",
          "Words that sound the same can mean different things. “Too” means also or more than "
          "enough. “Than” compares.",
          "The soup was to hot, hotter then the tea.",
          "The soup was too hot, hotter than the tea."),
    Habit("a_an", "a or an", "a / an",
          "“a” before a vowel sound or “an” before a consonant sound",
          "Stop at every “a” and “an”. Say the next word aloud: does it start with a vowel "
          "sound?",
          "Use “an” before a vowel sound (a, e, i, o, u) and “a” before any other sound.",
          "We saw a owl and an fox near a old shed.",
          "We saw an owl and a fox near an old shed."),
    Habit("small_words", "small words (the, in, to)", "小词与单复数",
          "a missing, extra or wrong article or preposition, or a noun in the wrong singular "
          "or plural form. Not a/an before a vowel or consonant sound (that is a_an)",
          "Read slowly with your finger under each word. Is a small word missing, extra or "
          "wrong?",
          "Small words like “the”, “in” and “at” must be there and must fit. Add an “s” when "
          "there is more than one.",
          "I ate apple and two sandwich on lunch.",
          "I ate an apple and two sandwiches at lunch.", broad=True),
    Habit("pronouns", "he, she, it and they", "代词一致",
          "a pronoun that does not match the person or thing it stands for, or that switches "
          "for the same character",
          "For each he, she, it or they, point to who it means. Is it the same all the way "
          "through?",
          "Keep one pronoun for each person, all the way through.",
          "Tom lost her hat, so he went back for them.",
          "Tom lost his hat, so he went back for it."),
    Habit("spelling", "spelling", "拼写",
          "a misspelled word that is not one of the sound-alike sets. Accept British, "
          "Australian and American spellings",
          "Read backwards, one word at a time. Which words look wrong? Say them in parts.",
          "Break a long word into parts and spell each part.",
          "We had a wonderfull holliday.",
          "We had a wonderful holiday."),
)
HABITS: dict[str, Habit] = {h.id: h for h in _ALL}


def habit_for_skill(skill: str) -> str | None:
    """Map a marker's free-form skill id onto a habit, if it clearly is one."""
    s = skill.lower()
    for key, hid in (("homophone", "homophones"), ("spell", "spelling"),
                     ("agreement", "subject_verb_agreement"), ("boundar", "sentence_boundaries"),
                     ("run_on", "sentence_boundaries"), ("comma_splice", "sentence_boundaries"),
                     ("tense", "tense"), ("capital", "capitals"), ("apostrophe", "apostrophes"),
                     ("speech", "speech_punctuation"), ("dialogue_punct", "speech_punctuation"),
                     ("pronoun", "pronouns"), ("article", "small_words"),
                     ("plural", "small_words"), ("preposition", "small_words")):
        if key in s:
            return hid
    return None


# ---- watch list (pure) ------------------------------------------------------------------

@dataclass(frozen=True)
class Piece:
    """What one first draft showed."""
    essay_id: int
    words: int
    has_speech: bool
    counts: dict[str, int]
    genre: str = "narrative"

    def tests(self, habit: str) -> bool:
        """A piece without dialogue says nothing about punctuating dialogue."""
        return habit != "speech_punctuation" or self.has_speech

    def clean(self, habit: str) -> bool:
        n = self.counts.get(habit, 0)
        if habit == "spelling":
            return n * 100 <= SPELLING_PER_100 * max(1, self.words)
        return n == 0


@dataclass
class Watched:
    habit: str
    joined: int       # essay id
    streak: int = 0   # pieces in a row without it
    total: int = 0


@dataclass
class Profile:
    watching: list[Watched] = field(default_factory=list)  # oldest first
    retired: dict[str, int] = field(default_factory=dict)  # habit -> essay that retired it

    def shown(self, genre: str) -> list[Watched]:
        """The goals for a piece of this genre: dialogue belongs to stories."""
        return [w for w in self.watching
                if w.habit != "speech_punctuation" or genre == "narrative"][:MAX_WATCH]


def profile(pieces: list[Piece]) -> Profile:
    """Replay the pieces in order. Longest-watched habits come first (broad ones last), so the
    child keeps the same few goals until they stick."""
    on: dict[str, Watched] = {}
    retired: dict[str, int] = {}
    recent: dict[str, list[bool]] = {h: [] for h in HABITS}
    totals = dict.fromkeys(HABITS, 0)
    for p in pieces:
        for h in HABITS:
            if not p.tests(h):
                continue
            clean = p.clean(h)
            totals[h] += p.counts.get(h, 0)
            recent[h] = (recent[h] + [not clean])[-JOIN_WINDOW:]
            w = on.get(h)
            if w:
                w.streak = w.streak + 1 if clean else 0
                if w.streak >= CLEAN_TO_RETIRE:
                    del on[h]
                    retired[h] = p.essay_id
                    recent[h] = []
            elif not clean and sum(recent[h]) >= JOIN_HITS:
                on[h] = Watched(h, p.essay_id)
                retired.pop(h, None)
    for h, w in on.items():
        w.total = totals[h]
    return Profile(sorted(on.values(), key=lambda w: (
        HABITS[w.habit].broad, w.joined, -w.total)), retired)


def is_a_an(quote: str, fix: str) -> bool:
    """True when a correction swaps “a” and “an”."""
    q, f = quote.lower().split(), fix.lower().split()
    return len(q) == len(f) and any({a, b} == {"a", "an"} for a, b in zip(q, f))


def split_out_a_an(store: Store) -> int:
    """Errors recorded as small_words before a_an existed move to it. Safe to repeat."""
    rows = store.all("SELECT id, quote, fix FROM essay_errors WHERE habit = 'small_words'")
    ids = [r["id"] for r in rows if is_a_an(r["quote"], r["fix"])]
    for i in ids:
        store.exec("UPDATE essay_errors SET habit = 'a_an' WHERE id = ?", (i,))
    return len(ids)


# ---- stored history ---------------------------------------------------------------------

class HabitBook:
    def __init__(self, store: Store) -> None:
        self.store = store

    def pieces(self, *, before: int | None = None, through: int | None = None) -> list[Piece]:
        rows = self.store.all(
            "SELECT s.*, COALESCE(e.genre, 'narrative') AS genre FROM error_scans s "
            "LEFT JOIN essays e ON e.id = s.essay_id ORDER BY s.essay_id")
        counts: dict[int, dict[str, int]] = {}
        for r in self.store.all("SELECT essay_id, habit, COUNT(*) AS n FROM essay_errors "
                                "GROUP BY essay_id, habit"):
            counts.setdefault(r["essay_id"], {})[r["habit"]] = r["n"]
        return [Piece(r["essay_id"], r["words"], bool(r["has_speech"]),
                      counts.get(r["essay_id"], {}), r["genre"]) for r in rows
                if (before is None or r["essay_id"] < before)
                and (through is None or r["essay_id"] <= through)]

    def errors(self, essay_id: int) -> list[dict] | None:
        """Errors found in the draft, or None if it was never scanned."""
        if self.store.one("SELECT 1 FROM error_scans WHERE essay_id = ?", (essay_id,)) is None:
            return None
        return [dict(r) for r in self.store.all(
            "SELECT * FROM essay_errors WHERE essay_id = ? ORDER BY start, id", (essay_id,))]

    def shown_habits(self, genre: str, before: int | None = None) -> list[str]:
        return [w.habit for w in profile(self.pieces(before=before)).shown(genre)]

    def checklist(self, genre: str, before: int | None = None) -> list[dict]:
        out = []
        for w in profile(self.pieces(before=before)).shown(genre):
            h = HABITS[w.habit]
            out.append({"habit": h.id, "label": h.label, "check": h.check,
                        "streak": w.streak, "need": CLEAN_TO_RETIRE,
                        "words": self._words(before) if h.id == "spelling" else []})
        return out

    def _words(self, before: int | None) -> list[str]:
        """Correct spellings of words missed lately, most often missed first."""
        seen: dict[str, tuple[int, int, str]] = {}  # times missed, latest id, as written
        for r in self.store.all("SELECT id, fix FROM essay_errors WHERE habit = 'spelling' "
                                "AND essay_id < ? ORDER BY id", (before or 1 << 60,)):
            w = r["fix"].strip(" .,!?;:\"'")
            if w and " " not in w:
                seen[w.lower()] = (seen.get(w.lower(), (0,))[0] + 1, r["id"], w)
        return [w for _, _, w in sorted(seen.values(), reverse=True)[:MAX_WORDS]]
