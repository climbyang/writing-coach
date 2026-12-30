// Writing Coach tablet client: one screen per stage, driven by GET /api/today.

import { setToken, hasToken, safeApi } from "./api";
import { fmtClock, GENRE_LABEL, h, highlighted, mount } from "./dom";
import { blockPaste, DraftState, PASTE_NOTE } from "./draft";
import { makeEditor } from "./editor";

let cleanups: Array<() => void> = [];
// Set when a revision is handed in, so the before/after comparison is shown once even if
// more writing is allowed today.
const SHOW_COMPARE = "wc_show_compare";

function reset(): void {
  for (const c of cleanups) c();
  cleanups = [];
}

function every(ms: number, fn: () => void): void {
  const id = window.setInterval(fn, ms);
  cleanups.push(() => window.clearInterval(id));
}

function later(ms: number, fn: () => void): void {
  const id = window.setTimeout(fn, ms);
  cleanups.push(() => window.clearTimeout(id));
}

const SAVE_LABEL: Record<DraftState, string> = {
  saved: "Saved ✓",
  saving: "Saving…",
  unsaved: "Not saved yet",
  offline: "Offline — saved on this iPad",
  closed: "Time is up",
  conflict: "Choose a version",
};

function header(title: string, ...right: (Node | string)[]): HTMLElement {
  return h("header", { class: "top" }, h("h1", {}, title), h("div", { class: "top-right" }, ...right));
}

function message(title: string, body: string, action?: [string, () => void]): void {
  mount(h("main", { class: "center" },
    h("h2", {}, title),
    h("p", { class: "lead" }, body),
    action ? h("button", { class: "btn", onclick: action[1] }, action[0]) : null));
}

// The home-screen app keeps its own storage, separate from Safari, and cannot open the
// pairing link, so the 6-digit code from Telegram can also be typed in here.
function setupView(): void {
  const note = h("p", { class: "lead" }, "Ask a parent to send /pair to the bot in Telegram, then type the 6-digit code here.");
  const input = h("input", {
    class: "code-input", type: "text", inputmode: "numeric", autocomplete: "one-time-code",
    maxlength: "6", placeholder: "123456",
  }) as HTMLInputElement;
  const btn = h("button", { class: "btn" }, "Connect") as HTMLButtonElement;
  const go = async () => {
    const code = input.value.replace(/\D/g, "");
    if (code.length !== 6) return void (note.textContent = "The code has 6 digits.");
    btn.disabled = true;
    const r = await safeApi("POST", "/api/pair", { code });
    btn.disabled = false;
    if (r.ok && r.data?.token) {
      setToken(r.data.token);
      return void route();
    }
    note.textContent = r.status === 0
      ? "Can't reach the writing coach. Check the Wi-Fi, then try again."
      : "That code didn't work. It may have expired — ask for a new one.";
  };
  btn.onclick = go;
  input.addEventListener("keydown", (ev) => { if ((ev as KeyboardEvent).key === "Enter") void go(); });
  mount(h("main", { class: "center" }, h("h2", {}, "This iPad isn't set up yet"), note,
    h("div", { class: "row center-row" }, input, btn)));
  input.focus();
}

// ---- routing -------------------------------------------------------------------------

async function route(): Promise<void> {
  reset();
  if (!hasToken()) {
    return setupView();
  }
  const r = await safeApi("GET", "/api/today");
  if (r.status === 0) {
    message("Can't reach the writing coach", "Check the Wi-Fi, then try again.", ["Try again", route]);
    return;
  }
  if (r.status === 403) {
    return setupView();
  }
  const t = r.data;
  const pending = sessionStorage.getItem(SHOW_COMPARE);
  if (pending && (t.mode === "offers" || t.mode === "done_today" || t.mode === "week_done")) {
    sessionStorage.removeItem(SHOW_COMPARE);
    if (t.mode === "offers") return compareView(Number(pending));
  }
  switch (t.mode) {
    case "offers": return offersView(t);
    case "writing": return writeView(t.essay_id);
    case "assessing":
    case "reassessing": return waitingView(t.mode);
    case "assess_failed":
    case "reassess_failed": return failedView(t.essay_id);
    case "coaching": return coachView(t.essay_id);
    case "revising": return reviseView(t.essay_id);
    case "done_today":
    case "week_done": return doneView(t);
    default: message("Something unexpected happened", "Please try again.", ["Try again", route]);
  }
}

// ---- offers --------------------------------------------------------------------------

function weekChips(week: any): HTMLElement {
  const left = week.left as Record<string, number>;
  const quota = week.quota as Record<string, number>;
  const chips = Object.keys(quota).filter((g) => quota[g] > 0).map((g) =>
    h("span", { class: `chip ${left[g] === 0 ? "done" : ""}` },
      `${GENRE_LABEL[g]} ${quota[g] - left[g]}/${quota[g]}`));
  return h("div", { class: "chips" }, h("span", { class: "muted" }, "This week: "), ...chips);
}

function starBar(t: any): HTMLElement {
  const left = t.next_card_at ? t.next_card_at - t.stars : 0;
  return h("button", { class: "star-bar", onclick: () => void progressView() },
    h("strong", {}, `⭐ ${t.stars ?? 0}`),
    left > 0 ? ` · ${left} more for your next reward card` : "",
    h("span", { class: "muted" }, " · My trophies ›"));
}

function noteCards(t: any): HTMLElement[] {
  return ((t.notes ?? []) as any[]).map((n) => {
    const card = h("div", { class: "card note" }, h("h3", {}, "A reader loved this 💛"),
      h("p", {}, h("q", {}, n.quote)), n.comment ? h("p", {}, n.comment) : null,
      h("button", { class: "btn secondary", onclick: async () => {
        await safeApi("POST", `/api/notes/${n.id}/seen`);
        card.remove();
      } }, "Thanks!"));
    return card;
  });
}

function offersView(t: any): void {
  const cards = t.offers.map((o: any) => h("article", { class: "card topic" },
    h("div", { class: "genre" }, GENRE_LABEL[o.genre]),
    h("h3", {}, o.title),
    h("p", { class: "prompt" }, o.prompt),
    o.written_before ? h("p", { class: "muted small" },
      `✍️ You wrote this on ${o.written_before}. Write it again and see how much better you can make it.`) : null,
    h("button", { class: "btn", onclick: () => confirmStart(o, t.timer_min, o.checklist ?? []) },
      `Choose this one`)));
  const warm = (t.warmup ?? []) as string[];
  mount(header("Today's writing"),
    h("main", {},
      starBar(t),
      ...noteCards(t),
      weekChips(t.week),
      warm.length ? h("div", { class: "card goals" }, h("h3", {}, "Warm up first ✏️"),
        h("p", {}, `${warm.length} of your own spelling words. It takes two minutes and earns a star.`),
        h("button", { class: "btn secondary", onclick: () => warmupView(warm) }, "Start the warm-up")) : null,
      h("p", { class: "lead" }, `Pick one topic. You'll have ${t.timer_min} minutes, just like a real test. Show what you can do! 🌟`),
      h("div", { class: "cards" }, ...cards)));
}

// ---- personal checklist --------------------------------------------------------------

function checkText(c: any): string {
  return c.words.length ? `${c.check} Words to watch: ${c.words.join(", ")}.` : c.check;
}

function moveCard(goal: any): HTMLElement | null {
  if (!goal) return null;
  return h("div", { class: "card move" }, h("h3", {}, `Writer's move: ${goal.label} ✨`),
    h("p", {}, goal.tip),
    h("p", { class: "example" }, "Plain: ", goal.weak, h("br"), "Stronger: ", goal.strong),
    h("p", { class: "muted small" },
      `Show this move in ${goal.need} pieces to win its trophy. So far: ${goal.count} of ${goal.need}.`));
}

function goalsCard(checklist: any[]): HTMLElement | null {
  if (!checklist.length) return null;
  return h("div", { class: "card goals" }, h("h3", {}, "Your goals this time 🎯"),
    ...checklist.map((c: any) => h("p", {}, h("strong", {}, c.label), ` — ${checkText(c)}`,
      c.streak ? h("span", { class: "chip done" }, `${c.streak} of ${c.need} in a row ⭐`) : null)),
    h("p", { class: "muted small" }, `Keep a goal for ${checklist[0].need} pieces in a row and it comes off your list.`));
}

// Reading back takes time, so handing in opens only after this long.
const CHECK_SECONDS = 60;

/** Reads the child's own words aloud: missing and wrong words are easier to hear than see. */
function listenButton(getText: () => string): HTMLElement | null {
  const synth = window.speechSynthesis;
  if (!synth || typeof SpeechSynthesisUtterance === "undefined") return null;
  const idle = "🔊 Listen to my writing";
  const btn = h("button", { class: "btn secondary" }, idle) as HTMLButtonElement;
  let queue: SpeechSynthesisUtterance[] = [];  // kept so iOS does not drop them mid-speech
  const stop = () => {
    synth.cancel();
    queue = [];
    btn.textContent = idle;
  };
  btn.onclick = () => {
    if (queue.length) return stop();
    const parts = getText().match(/[^.!?\n]+[.!?"”’')]*/g) ?? [];
    queue = parts.map((p) => p.trim()).filter(Boolean).map((p) => {
      const u = new SpeechSynthesisUtterance(p);
      u.lang = "en-AU";
      u.rate = 0.85;
      return u;
    });
    if (!queue.length) return;
    queue[queue.length - 1].onend = stop;
    btn.textContent = "⏹ Stop";
    queue.forEach((u) => synth.speak(u));
  };
  cleanups.push(() => synth.cancel());
  return h("div", { class: "row" }, btn);
}

function selfCheck(checklist: any[], getText: () => string, onHandIn: () => void): HTMLElement {
  const boxes = checklist.map(() => h("input", { type: "checkbox" }) as HTMLInputElement);
  const btn = h("button", { class: "btn", disabled: true, onclick: onHandIn }, "Hand in") as HTMLButtonElement;
  const opened = Date.now();
  const refresh = () => {
    const wait = Math.ceil(CHECK_SECONDS - (Date.now() - opened) / 1000);
    btn.disabled = wait > 0 || !boxes.every((b) => b.checked);
    btn.textContent = wait > 0 ? `Hand in (opens in ${wait} s)` : "Hand in";
  };
  boxes.forEach((b) => b.addEventListener("change", refresh));
  every(500, refresh);
  refresh();
  return h("div", { class: "self-check" },
    h("h3", {}, "Check your writing first 🔍"),
    h("p", {}, "Listen to it or read it again from the start. Fix what you find in your writing, then tick each one. Every slip you catch yourself earns a star."),
    listenButton(getText),
    ...checklist.map((c: any, i: number) => h("label", { class: "check-item" }, boxes[i],
      h("span", {}, h("strong", {}, c.label), ` — ${checkText(c)}`))),
    h("div", { class: "row" }, btn));
}

function confirmStart(o: any, minutes: number, checklist: any[]): void {
  mount(h("main", { class: "center" },
    h("div", { class: "genre" }, GENRE_LABEL[o.genre]),
    h("h2", {}, o.title),
    h("p", { class: "prompt big" }, o.prompt),
    moveCard(o.goal) ?? "",
    goalsCard(checklist) ?? "",
    h("p", { class: "lead" }, `The timer starts when you press Start and keeps going even if the iPad goes to sleep. You have ${minutes} minutes.`),
    h("div", { class: "row" },
      h("button", { class: "btn secondary", onclick: route }, "Back"),
      h("button", { class: "btn", onclick: async (e: Event) => {
        (e.target as HTMLButtonElement).disabled = true;
        const r = await safeApi("POST", "/api/essays", { topic_id: o.id });
        if (!r.ok) return message("Couldn't start", "Please try again.", ["OK", route]);
        route();
      } }, "Start writing"))));
}

// ---- timed writing -------------------------------------------------------------------

async function loadEssay(id: number): Promise<any | null> {
  const r = await safeApi("GET", `/api/essays/${id}`);
  if (!r.ok) {
    message("Can't load your writing", "Check the Wi-Fi, then try again.", ["Try again", route]);
    return null;
  }
  return r.data;
}

async function writeView(id: number): Promise<void> {
  const v = await loadEssay(id);
  if (!v) return;
  const e = v.essay;
  const deadline = Date.parse(e.deadline_at);
  const timer = h("span", { class: "timer" }, "");
  const words = h("span", { class: "words" }, "0 words");
  const saveState = h("span", { class: "save" }, SAVE_LABEL.saved);
  const editor = makeEditor({
    essayId: id, phase: "draft", text: e.draft_text, rev: e.draft_rev,
    kept: e.draft_kept ?? e.draft_text,
    startedAt: Date.parse(e.started_at),
    onWords: (n) => (words.textContent = `${n} word${n === 1 ? "" : "s"}`),
    onState: (s) => (saveState.textContent = SAVE_LABEL[s]),
  });
  cleanups.push(editor.stop);

  let finishing = false;
  const finish = async (auto: boolean) => {
    if (finishing || (!auto && editor.askIfLost())) return;
    finishing = true;
    editor.lock(true);
    const saved = await editor.draft.flush();
    if (!saved && auto) {
      // Time is up but the last words did not reach the server. The server hands in its
      // copy at the deadline; this iPad keeps its copy so nothing is lost.
      return route();
    }
    const r = saved
      ? await safeApi("POST", `/api/essays/${id}/submit`,
        { rev: editor.draft.rev, short_ok: auto || editor.shortOk() })
      : { ok: false, status: 0, data: null };
    if (r.ok) {
      editor.draft.clearLocal();
      route();
    } else if (r.status === 409) {
      writeView(id);  // another copy is newer: reopening shows both versions to choose from
    } else if (r.data?.error === "lost_text" || r.data?.error === "blank") {
      finishing = false;
      editor.lock(false);
      if (r.data.error === "blank") blankNote.hidden = false;
      else editor.showLost();
    } else {
      finishing = false;
      editor.lock(auto);
      message("Couldn't hand in yet", "Your writing is safe on this iPad. Check the Wi-Fi and try again.",
        ["Try again", () => writeView(id)]);
    }
  };

  const tick = () => {
    const left = deadline - Date.now();
    timer.textContent = fmtClock(left);
    timer.classList.toggle("low", left < 5 * 60000);
    if (left <= 0) void finish(true);
  };
  tick();
  every(500, tick);

  const checklist = (v.checklist ?? []) as any[];
  const submitBtn = h("button", { class: "btn", onclick: async () => {
    blankNote.hidden = !!editor.textarea.value.trim() || editor.askIfLost();
    if (!editor.textarea.value.trim()) return;
    if (checklist.length) {
      if (confirmBox.hidden) {
        submitBtn.disabled = true;
        // Save first: the server keeps this version to show what the check changed.
        const ok = await editor.draft.flush()
          && (await safeApi("POST", `/api/essays/${id}/self-check`)).ok;
        submitBtn.disabled = false;
        checkNote.hidden = ok;
        if (!ok) return;
        submitBtn.hidden = true;
        confirmBox.replaceChildren(selfCheck(checklist, () => editor.textarea.value, () => void finish(false)));
        confirmBox.hidden = false;
      }
      return confirmBox.scrollIntoView({ block: "start", behavior: "smooth" });
    }
    const n = editor.textarea.value.trim().split(/\s+/).filter(Boolean).length;
    confirmBox.replaceChildren(
      h("p", {}, `Hand in now with ${n} words? You can't change it after this — but you'll get to improve it with your teacher next.`),
      h("div", { class: "row" },
        h("button", { class: "btn secondary", onclick: () => (confirmBox.hidden = true) }, "Keep writing"),
        h("button", { class: "btn", onclick: () => void finish(false) }, "Hand in")));
    confirmBox.hidden = false;
  } }, checklist.length ? "I've finished — check it" : "Hand in") as HTMLButtonElement;
  const confirmBox = h("div", { class: "confirm", hidden: true });
  const blankNote = h("p", { class: "status", hidden: true },
    "There's nothing in the box yet. Write something first, then hand it in. ✏️");
  const checkNote = h("p", { class: "status", hidden: true },
    "Couldn't save just now. Your writing is safe on this iPad. Check the Wi-Fi, then press the button again.");

  const questions = (v.plan?.questions ?? []) as string[];
  const writingPart = h("div", {}, confirmBox, editor.el, blankNote, checkNote, h("div", { class: "row end" }, submitBtn));
  const planBox = h("div", {});
  const showPlan = (answers: string[]) => planBox.replaceChildren(h("details", { class: "task" },
    h("summary", {}, "My plan"),
    ...questions.map((q, i) => h("p", {}, h("strong", {}, `${q} `), answers[i] ?? ""))));
  if (v.plan?.answers) {
    showPlan(v.plan.answers);
  } else if (questions.length && !(e.draft_kept ?? e.draft_text).trim()) {
    writingPart.hidden = true;
    const key = `wc:plan:${id}`;
    let kept: string[] = [];
    try { kept = JSON.parse(sessionStorage.getItem(key) ?? "[]"); } catch { kept = []; }
    const inputs = questions.map((_, i) => {
      const box = h("textarea", { class: "attempt-box", rows: 2 }) as HTMLTextAreaElement;
      box.value = kept[i] ?? "";
      return box;
    });
    const go = h("button", { class: "btn", disabled: true }, "Start writing ✏️") as HTMLButtonElement;
    const ready = () => {
      go.disabled = !inputs.every((b) => b.value.trim().length >= 2);
      sessionStorage.setItem(key, JSON.stringify(inputs.map((b) => b.value)));
    };
    inputs.forEach((b) => b.addEventListener("input", ready));
    ready();
    go.onclick = async () => {
      go.disabled = true;
      const answers = inputs.map((b) => b.value.trim());
      const saved = await safeApi("PUT", `/api/essays/${id}/plan`, { fields: answers });
      if (saved.ok) sessionStorage.removeItem(key);
      showPlan(answers);
      writingPart.hidden = false;
      editor.textarea.focus();
    };
    planBox.replaceChildren(h("div", { class: "card goals" },
      h("h3", {}, "Plan first — about 4 minutes 🗺️"),
      h("p", {}, "Just a few words for each. Good writers think before they write, and a plan earns a star."),
      ...questions.flatMap((q, i) => [h("p", { class: "editor-label" }, q), inputs[i]]),
      h("div", { class: "row end" }, go)));
  }

  mount(
    header(e.title, saveState, words, timer),
    h("main", { class: "write" },
      h("details", { class: "task", open: true },
        h("summary", {}, `${GENRE_LABEL[e.genre]} · the task`),
        h("p", { class: "prompt" }, e.prompt)),
      v.goal ? h("p", { class: "muted small" }, `✨ Writer's move: ${v.goal.label}. ${v.goal.tip}`) : null,
      checklist.length ? h("p", { class: "muted small" }, `🎯 Goals: ${checklist.map((c) => c.label).join(" · ")}. Leave about 5 minutes to check.`) : null,
      planBox,
      writingPart));
  if (!writingPart.hidden) editor.textarea.focus();
}

// ---- waiting / failure ---------------------------------------------------------------

function waitingView(mode: string): void {
  message(mode === "assessing" ? "Your teacher is reading your writing… 📖" : "Checking your improved writing… 🔍",
    "This usually takes a minute or two.");
  later(4000, route);
}

function failedView(id: number): void {
  message("Your teacher is busy right now", "Your writing is saved. Try again in a minute.",
    ["Try again", async () => {
      await safeApi("POST", `/api/essays/${id}/retry-assess`);
      route();
    }]);
}

// ---- feedback + exercises ------------------------------------------------------------

function scoreBlock(a: any): HTMLElement {
  const rows = a.criteria.map((c: any) => h("tr", {},
    h("td", {}, c.label),
    h("td", { class: "num" }, c.level === null ? "–" : `${c.level} / ${c.max}`)));
  const total = a.total ? `${a.total.score} / ${a.total.max_assessed}` : "not enough to score";
  return h("details", { class: "scores" },
    h("summary", {}, `Practice score: ${total}`),
    h("p", { class: "muted small" }, "Practice estimate, not an official NAPLAN score."),
    h("table", {}, ...rows));
}

function moveLine(v: any): HTMLElement | null {
  const got = v.goal && (v.draft?.moves ?? []).find((m: any) => m.id === v.goal.id);
  if (!got) return null;
  return got.shown
    ? h("p", {}, h("strong", {}, `✨ Writer's move — ${v.goal.label}: you did it! `), h("q", {}, got.quote))
    : h("p", {}, h("strong", {}, `✨ Writer's move — ${v.goal.label}: `), "not yet in this piece. You'll practise it below.");
}

function caughtLine(v: any): HTMLElement | null {
  const c = v.caught;
  if (!c || !c.of) return null;
  return h("p", {}, h("strong", {}, "🔍 Your own check: "), c.n
    ? `you caught ${c.n} of ${c.of} slips yourself before handing in.`
    : `${c.of} slips got past your check this time. Listening to your writing helps you catch them.`);
}

function starsBlock(v: any): HTMLElement | null {
  const stars = (v.stars ?? []) as any[];
  if (!stars.length) return null;
  const sum = stars.reduce((n, s) => n + s.n, 0);
  return h("section", { class: "card stars" }, h("h3", {}, `You earned ${sum} ⭐ for this piece`),
    ...stars.map((s) => h("p", {}, `+${s.n}  ${s.note}`)),
    h("button", { class: "btn secondary", onclick: () => void progressView() }, "My trophies"));
}

function previousBlock(v: any): HTMLElement | null {
  if (!v.previous) return null;
  return h("details", {}, h("summary", {}, `Compare with what you wrote on ${v.previous.local_date}`),
    h("div", { class: "essay-text" }, v.previous.text));
}

function feedbackBlock(v: any, current: any): HTMLElement {
  const a = v.draft;
  const text: string = v.essay.revision_text ?? v.essay.draft_text;
  const spans: Array<[number, number]> = current.span[0] === null ? [] : [current.span];
  return h("section", { class: "feedback" },
    h("p", { class: "lead" }, a.summary),
    h("div", { class: "card good" }, h("h3", {}, "What you did well 🌟"),
      ...a.strengths.map((s: any) => h("p", {}, h("q", {}, s.quote), " — ", s.comment)),
      moveLine(v), caughtLine(v)),
    a.fact_flags.length ? h("div", { class: "card facts" }, h("h3", {}, "Let's check these facts 🔎"),
      ...a.fact_flags.map((f: any) => h("p", {}, h("q", {}, f.quote), " — ", f.comment))) : null,
    h("details", {}, h("summary", {}, "Show my whole piece"), highlighted(text, spans)),
    scoreBlock(a));
}

async function coachView(id: number): Promise<void> {
  const v = await loadEssay(id);
  if (!v) return;
  const exercises = v.exercises as any[];
  const current = exercises.find((x) => x.status === "active" || x.status === "offer_skip");
  if (!current) return route();
  const ex = current.ready ? current : await openExercise(current.id);
  if (!ex) return;
  const done = exercises.filter((x) => x.status === "done" || x.status === "skipped").length;
  const card = exerciseCard(ex, () => void coachView(id));
  // The overall feedback is read once, at the start; after that the exercise comes first.
  const started = done > 0 || ex.attempts > 0 || ex.hint_level > 0;
  mount(header(v.essay.title, h("span", { class: "muted" }, `Fix ${done + 1} of ${exercises.length}`)),
    h("main", { class: "coach" }, ...(started
      ? [card, h("details", {}, h("summary", {}, "Show my feedback again"), feedbackBlock(v, ex))]
      : [feedbackBlock(v, ex), card])));
}

/** Praise for a finished exercise, shown until the child moves on. */
function doneCard(ex: any, next: () => void): void {
  const last = ex.history[ex.history.length - 1];
  mount(h("main", { class: "center" }, h("h2", {}, "Fixed! ✅"),
    h("p", { class: "lead" }, last.feedback),
    last.next_prompt ? h("p", { class: "nudge" }, last.next_prompt) : null as any,
    h("p", { class: "muted" }, "Your change is now in your piece."),
    h("button", { class: "btn", onclick: next }, "Next")));
}

async function openExercise(exId: number): Promise<any | null> {
  message("Getting your next exercise ready… ✏️", "One moment.");
  const r = await safeApi("POST", `/api/exercises/${exId}/open`);
  if (!r.ok) {
    message("Your teacher is busy right now", "Try again in a minute.", ["Try again", route]);
    return null;
  }
  return r.data;
}

const REFUSED: Record<string, string> = {
  unchanged: "You haven't changed anything yet. Find a place to fix, or press More help.",
  lost_text: "Some of your writing is missing. Keep this whole part in the box and change only what needs fixing.",
};

function exerciseCard(ex: any, refresh: () => void): HTMLElement {
  const s = ex.shown;
  const last = ex.history[ex.history.length - 1];
  const input = h("textarea", { class: "attempt-box passage-box", spellcheck: false,
    "aria-label": "Your writing" }) as HTMLTextAreaElement;
  input.setAttribute("autocorrect", "off");
  input.setAttribute("autocapitalize", "off");
  input.setAttribute("spellcheck", "false");
  // An accepted or half-right change is already in the passage; a rejected one is not.
  // Typing survives "More help" and a refresh.
  const key = `wc:ex:${ex.id}:${ex.attempts}`;
  input.value = sessionStorage.getItem(key) ?? (last?.verdict === "try_again" ? last.text : ex.passage);
  const grow = () => {
    input.style.height = "auto";
    input.style.height = `${input.scrollHeight + 4}px`;
  };
  input.addEventListener("input", () => {
    sessionStorage.setItem(key, input.value);
    grow();
  });
  requestAnimationFrame(grow);
  const status = h("p", { class: "status" }, "");
  blockPaste(input, { attempts: 0, chars: 0 }, () => {
    status.textContent = PASTE_NOTE;
  });

  const check = async (btn: HTMLButtonElement) => {
    const text = input.value.trim();
    if (!text) return;
    btn.disabled = true;
    status.textContent = "Your teacher is checking… ⏳";
    const r = await safeApi("POST", `/api/exercises/${ex.id}/attempt`, { text, n: ex.attempts + 1 });
    btn.disabled = false;
    if (r.ok) {
      sessionStorage.removeItem(key);
      return r.data.status === "done" ? doneCard(r.data, refresh) : refresh();
    }
    status.textContent = REFUSED[r.data?.error] ?? (r.status === 503 || r.status === 0
      ? "Your teacher didn't answer. Your answer is still here — try Check again."
      : r.status === 409 ? "That was already checked." : "Something went wrong. Try again.");
    if (r.status === 409) refresh();
  };
  const post = async (what: "hint" | "skip") => {
    await safeApi("POST", `/api/exercises/${ex.id}/${what}`);
    refresh();
  };

  return h("section", { class: "card exercise" },
    s.label ? h("h3", {}, `Fix: ${s.label}`) : null,
    h("p", {}, s.intro),
    s.wrong ? h("p", { class: "example" }, "✗ ", s.wrong, h("br"), "✓ ", s.right) : null,
    h("p", { class: "task-line" }, "🎯 ", s.task),
    s.starter ? h("p", { class: "hint" }, "You could start with: ", h("q", {}, s.starter)) : null,
    ...s.hints.map((t: string, i: number) => h("p", { class: "hint" }, `Hint ${i + 1}: `, t)),
    s.example ? h("p", { class: "example" }, "Here's a similar example (about something else): ", s.example) : null,
    last ? h("div", { class: `attempt ${last.verdict}` }, h("p", {}, last.feedback),
      last.next_prompt ? h("p", { class: "nudge" }, last.next_prompt) : null) : null,
    h("p", { class: "editor-label" }, "Your writing — change it right here:"),
    input,
    status,
    h("div", { class: "row" },
      ex.hint_level < 3 ? h("button", { class: "btn secondary", onclick: () => post("hint") }, "More help") : null,
      h("button", { class: "btn secondary", onclick: () => {
        input.value = ex.passage;
        sessionStorage.removeItem(key);
        status.textContent = "";
        grow();
      } }, "Undo my changes"),
      ex.status === "offer_skip" ? h("button", { class: "btn secondary", onclick: () => post("skip") }, "Skip for now") : null,
      h("button", { class: "btn", onclick: (e: Event) => check(e.target as HTMLButtonElement) }, "Check my answer")));
}

// ---- final read-through -------------------------------------------------------------------------

async function reviseView(id: number): Promise<void> {
  const v = await loadEssay(id);
  if (!v) return;
  const e = v.essay;
  const left = (v.left ?? []) as any[];
  const words = h("span", { class: "words" }, "");
  const saveState = h("span", { class: "save" }, SAVE_LABEL.saved);
  const editor = makeEditor({
    essayId: id, phase: "revision", text: e.revision_text ?? e.draft_text, rev: e.revision_rev,
    kept: e.revision_kept ?? e.revision_text ?? e.draft_text,
    startedAt: Date.now(),
    onWords: (n) => (words.textContent = `${n} words`),
    onState: (s) => (saveState.textContent = SAVE_LABEL[s]),
  });
  cleanups.push(editor.stop);
  const submit = async (btn: HTMLButtonElement) => {
    if (editor.askIfLost()) return;
    btn.disabled = true;
    editor.lock(true);
    if (!(await editor.draft.flush())) {
      btn.disabled = false;
      return message("Not saved yet", "Check the Wi-Fi, then try again.", ["OK", () => reviseView(id)]);
    }
    const r = await safeApi("POST", `/api/essays/${id}/revision/submit`, { rev: editor.draft.rev });
    if (!r.ok) {
      btn.disabled = false;
      editor.lock(false);
      if (r.status === 409) return reviseView(id);
      if (r.data?.error === "lost_text") return editor.showLost();
      return message("Couldn't hand in yet", "Your writing is safe on this iPad. Check the Wi-Fi and try again.", ["OK", () => reviseView(id)]);
    }
    editor.draft.clearLocal();
    sessionStorage.setItem(SHOW_COMPARE, String(id));
    route();
  };
  mount(header(`Last read: ${e.title}`, saveState, words),
    h("main", { class: "write" },
      h("p", { class: "lead" }, "Your fixes are already in. Read your piece once from start to end, and change anything you can make better. ✏️"),
      left.length ? h("div", { class: "card goals" }, h("h3", {}, "Can you find any more? 🔎"),
        h("p", {}, "Still hiding: ", left.map((x) => `about ${x.n} for ${x.label}`).join(", "), ".")) : null,
      h("details", {}, h("summary", {}, "Show my first draft"), h("div", { class: "essay-text" }, e.draft_text)),
      h("p", { class: "editor-label" }, "Your improved writing:"),
      editor.el,
      h("div", { class: "row end" },
        h("button", { class: "btn", onclick: (ev: Event) => submit(ev.target as HTMLButtonElement) }, "I've read it — finish"))));
}

// ---- done ----------------------------------------------------------------------------

async function doneView(t: any): Promise<void> {
  const weekDone = t.mode === "week_done";
  const parts: Node[] = [
    h("h2", {}, weekDone ? "This week's writing is all done! 🎉" : "Great work today! 🎉"),
    starBar(t),
    ...noteCards(t),
    weekChips(t.week),
  ];
  if (t.last_essay_id) {
    const r = await safeApi("GET", `/api/essays/${t.last_essay_id}`);
    if (r.ok) {
      for (const b of [starsBlock(r.data), r.data.compare ? compareBlock(r.data) : null, previousBlock(r.data)]) {
        if (b) parts.push(b);
      }
    }
  }
  parts.push(h("p", { class: "lead" }, weekDone ? "Enjoy your break. See you next week!" : "See you next time!"));
  mount(h("main", { class: "center" }, ...parts));
}

async function compareView(id: number): Promise<void> {
  const r = await safeApi("GET", `/api/essays/${id}`);
  if (!r.ok || !r.data.compare) return route();
  mount(h("main", { class: "center" }, h("h2", {}, "Well done for improving your writing! 🎉"),
    starsBlock(r.data) ?? "", compareBlock(r.data), previousBlock(r.data) ?? "",
    h("button", { class: "btn", onclick: route }, "Continue")));
}

// ---- spelling warm-up: look, cover, write, check -------------------------------------

const LOOK_SECONDS = 5;

function warmupView(words: string[]): void {
  reset();
  const answers: Array<{ word: string; typed: string }> = [];
  const step = (i: number) => {
    reset();
    if (i >= words.length) return void finish();
    const word = words[i];
    const count = h("p", { class: "muted" }, `Word ${i + 1} of ${words.length}`);
    const cover = () => {
      reset();
      const input = h("input", { class: "code-input word-input", type: "text", autocomplete: "off",
        spellcheck: false }) as HTMLInputElement;
      input.setAttribute("autocorrect", "off");
      input.setAttribute("autocapitalize", "off");
      const next = () => {
        if (!input.value.trim()) return;
        answers.push({ word, typed: input.value });
        step(i + 1);
      };
      input.addEventListener("keydown", (ev) => { if ((ev as KeyboardEvent).key === "Enter") next(); });
      input.addEventListener("paste", (ev) => ev.preventDefault());
      mount(h("main", { class: "center" }, count, h("h2", {}, "Now write it"),
        h("div", { class: "row center-row" }, input, h("button", { class: "btn", onclick: next }, "Next"))));
      input.focus();
    };
    mount(h("main", { class: "center" }, count,
      h("p", { class: "lead" }, "Look at the word. Say it in parts. Find the tricky bit."),
      h("p", { class: "flash-word" }, word),
      h("button", { class: "btn", onclick: cover }, "I've got it — cover it")));
    later(LOOK_SECONDS * 1000, cover);
  };
  const finish = async () => {
    message("Checking… ✏️", "One moment.");
    const r = await safeApi("POST", "/api/warmup", { answers });
    if (!r.ok) return message("Couldn't check your words", "Check the Wi-Fi, then try again.", ["OK", route]);
    const typed = new Map(answers.map((a) => [a.word, a.typed]));
    const rows = (r.data.results as any[]).map((x) => h("p", { class: x.ok ? "" : "status" },
      x.ok ? `✓ ${x.word}` : `✗ you wrote “${typed.get(x.word) ?? ""}” — it is “${x.word}”`));
    const learned = (r.data.learned ?? []) as string[];
    mount(h("main", { class: "center" }, h("h2", {}, "Warm-up done! ⭐"),
      h("section", { class: "card" }, ...rows),
      learned.length ? h("p", { class: "lead" }, `Learned for good: ${learned.join(", ")} 🏆`) : null,
      h("p", { class: "muted" }, "Spell a word right on 3 different days and its card is yours."),
      h("button", { class: "btn", onclick: route }, "Continue")));
  };
  step(0);
}

// ---- stars, trophies and word cards ---------------------------------------------------

async function progressView(): Promise<void> {
  reset();
  const r = await safeApi("GET", "/api/progress");
  if (!r.ok) return message("Can't load your trophies", "Check the Wi-Fi, then try again.", ["Back", route]);
  const p = r.data;
  const chips = (items: string[], cls = "") => h("div", { class: "chips left" },
    ...items.map((t) => h("span", { class: `chip ${cls}` }, t)));
  const left = p.next_card_at ? p.next_card_at - p.stars : 0;
  mount(header("My trophies", h("button", { class: "btn secondary", onclick: route }, "Back")),
    h("main", {},
      h("section", { class: "card stars" }, h("p", { class: "big" }, `⭐ ${p.stars} stars`),
        p.next_card_at ? h("p", {}, left > 0
          ? `${left} more stars for your next reward card: ${p.treat}`
          : "A reward card is on its way!") : null,
        p.cards.length ? h("p", {}, `Reward cards earned: ${p.cards.length}. Take each card to a parent to swap it.`) : null),
      h("section", { class: "card" }, h("h3", {}, "Trophies 🏆"),
        p.trophies.length ? chips(p.trophies.map((t: any) => `🏆 ${t.label}`), "done")
          : h("p", { class: "muted" }, "Keep a goal for 3 pieces in a row to win your first trophy."),
        p.goals.length ? h("p", { class: "muted small" }, "Working on: " +
          p.goals.map((g: any) => `${g.label} (${g.streak}/3)`).join(" · ")) : null),
      p.moves.length ? h("section", { class: "card" }, h("h3", {}, "Writer's moves ✨"),
        ...p.moves.map((m: any) => h("p", {}, h("strong", {}, `${GENRE_LABEL[m.genre]}: ${m.label}`),
          ` — ${m.count} of ${m.need}`))) : null,
      h("section", { class: "card" }, h("h3", {}, "Word cards 🃏"),
        p.words.learned.length ? chips(p.words.learned.map((w: string) => `✓ ${w}`), "done") : null,
        p.words.learning.length ? chips(p.words.learning.map((w: any) => `${w.word} ${"●".repeat(w.streak)}${"○".repeat(Math.max(0, 3 - w.streak))}`))
          : h("p", { class: "muted" }, "No words to learn right now."),
      ),
      p.notes.length ? h("section", { class: "card note" }, h("h3", {}, "Lines a reader loved 💛"),
        ...p.notes.map((n: any) => h("p", {}, h("q", {}, n.quote), n.comment ? ` — ${n.comment}` : ""))) : null,
      p.recent.length ? h("section", { class: "card" }, h("h3", {}, "Latest stars"),
        ...p.recent.map((s: any) => h("p", {}, `+${s.n}  ${s.note}`))) : null));
}

function compareBlock(v: any): HTMLElement {
  const c = v.compare;
  const rows = c.criteria.map((r: any) => {
    const up = r.before !== null && r.after !== null && r.after > r.before;
    return h("tr", { class: up ? "up" : "" }, h("td", {}, r.label),
      h("td", { class: "num" }, r.before ?? "–"), h("td", { class: "num" }, r.after ?? "–"),
      h("td", { class: "num" }, String(r.max)));
  });
  const fmt = (t: any) => (t ? `${t.score} / ${t.max_assessed}` : "–");
  return h("section", { class: "card compare" },
    h("h3", {}, `${v.essay.title}: first draft → improved`),
    h("p", { class: "big" }, `${fmt(c.before)} → ${fmt(c.after)}`),
    h("table", {}, h("tr", {}, h("th", {}, ""), h("th", { class: "num" }, "First"), h("th", { class: "num" }, "Improved"), h("th", { class: "num" }, "Max")), ...rows),
    h("p", { class: "muted small" }, "Practice estimate, not an official NAPLAN score."),
    v.revision?.summary ? h("p", {}, v.revision.summary) : null);
}

window.addEventListener("pageshow", () => void route());
