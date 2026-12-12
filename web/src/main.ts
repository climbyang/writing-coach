// Writing Coach tablet client: one screen per stage, driven by GET /api/today.

import { setToken, hasToken, safeApi } from "./api";
import { fmtClock, GENRE_LABEL, h, highlighted, mount } from "./dom";
import { DraftState } from "./draft";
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

function offersView(t: any): void {
  const cards = t.offers.map((o: any) => h("article", { class: "card topic" },
    h("div", { class: "genre" }, GENRE_LABEL[o.genre]),
    h("h3", {}, o.title),
    h("p", { class: "prompt" }, o.prompt),
    h("button", { class: "btn", onclick: () => confirmStart(o, t.timer_min) },
      `Choose this one`)));
  mount(header("Today's writing"),
    h("main", {},
      weekChips(t.week),
      h("p", { class: "lead" }, `Pick one topic. You'll have ${t.timer_min} minutes, just like a real test. No hints while you write — show what you can do! 🌟`),
      h("div", { class: "cards" }, ...cards)));
}

function confirmStart(o: any, minutes: number): void {
  mount(h("main", { class: "center" },
    h("div", { class: "genre" }, GENRE_LABEL[o.genre]),
    h("h2", {}, o.title),
    h("p", { class: "prompt big" }, o.prompt),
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
    startedAt: Date.parse(e.started_at),
    onWords: (n) => (words.textContent = `${n} word${n === 1 ? "" : "s"}`),
    onState: (s) => (saveState.textContent = SAVE_LABEL[s]),
  });
  cleanups.push(editor.stop);

  let finishing = false;
  const finish = async (auto: boolean) => {
    if (finishing) return;
    finishing = true;
    editor.textarea.readOnly = true;
    const saved = await editor.draft.flush();
    if (!saved && auto) {
      // Time is up but the last words did not reach the server. The server hands in its
      // copy at the deadline; this iPad keeps its copy so nothing is lost.
      return route();
    }
    const r = saved
      ? await safeApi("POST", `/api/essays/${id}/submit`, { rev: editor.draft.rev })
      : { ok: false, status: 0, data: null };
    if (r.ok) {
      editor.draft.clearLocal();
      route();
    } else if (r.status === 409) {
      writeView(id);  // another copy is newer: reopening shows both versions to choose from
    } else {
      finishing = false;
      editor.textarea.readOnly = auto;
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

  const submitBtn = h("button", { class: "btn", onclick: () => {
    const n = editor.textarea.value.trim().split(/\s+/).filter(Boolean).length;
    confirmBox.replaceChildren(
      h("p", {}, `Hand in now with ${n} words? You can't change it after this — but you'll get to improve it with your teacher next.`),
      h("div", { class: "row" },
        h("button", { class: "btn secondary", onclick: () => (confirmBox.hidden = true) }, "Keep writing"),
        h("button", { class: "btn", onclick: () => void finish(false) }, "Hand in")));
    confirmBox.hidden = false;
  } }, "Hand in");
  const confirmBox = h("div", { class: "confirm", hidden: true });

  mount(
    header(e.title, saveState, words, timer),
    h("main", { class: "write" },
      h("details", { class: "task", open: true },
        h("summary", {}, `${GENRE_LABEL[e.genre]} · the task`),
        h("p", { class: "prompt" }, e.prompt)),
      editor.el,
      confirmBox,
      h("div", { class: "row end" }, submitBtn)));
  editor.textarea.focus();
}

// ---- waiting / failure ---------------------------------------------------------------

function waitingView(mode: string): void {
  message(mode === "assessing" ? "Your teacher is reading your writing… 📖" : "Checking your improved writing… 🔍",
    "This usually takes less than a minute.");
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

function feedbackBlock(v: any): HTMLElement {
  const a = v.draft;
  const text: string = v.essay.draft_text;
  const spans: Array<[number, number]> = a.priorities.map((p: any) => [p.start, p.end]);
  return h("section", { class: "feedback" },
    h("p", { class: "lead" }, a.summary),
    h("div", { class: "card good" }, h("h3", {}, "What you did well 🌟"),
      ...a.strengths.map((s: any) => h("p", {}, h("q", {}, s.quote), " — ", s.comment))),
    a.fact_flags.length ? h("div", { class: "card facts" }, h("h3", {}, "Let's check these facts 🔎"),
      ...a.fact_flags.map((f: any) => h("p", {}, h("q", {}, f.quote), " — ", f.comment))) : null,
    h("details", {}, h("summary", {}, "Show my writing"), highlighted(text, spans)),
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
  mount(header(v.essay.title, h("span", { class: "muted" }, `Exercise ${done + 1} of ${exercises.length}`)),
    h("main", { class: "coach" }, feedbackBlock(v), exerciseCard(ex, () => coachView(id))));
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

function exerciseCard(ex: any, refresh: () => void): HTMLElement {
  const s = ex.shown;
  const input = h("textarea", { class: "attempt-box", rows: 3, spellcheck: false,
    "aria-label": "Your answer" }) as HTMLTextAreaElement;
  input.setAttribute("autocorrect", "off");
  input.setAttribute("autocapitalize", "off");
  const last = ex.history[ex.history.length - 1];
  input.value = last && last.verdict !== "correct" ? last.text : (s.starter || "");
  const status = h("p", { class: "status" }, "");
  const pasteStats = { attempts: 0, chars: 0 };
  input.addEventListener("paste", (e) => { e.preventDefault(); pasteStats.attempts++; });

  const check = async (btn: HTMLButtonElement) => {
    const text = input.value.trim();
    if (!text) return;
    btn.disabled = true;
    status.textContent = "Your teacher is checking… ⏳";
    const r = await safeApi("POST", `/api/exercises/${ex.id}/attempt`, { text, n: ex.attempts + 1 });
    btn.disabled = false;
    if (r.ok) return refresh();
    status.textContent = r.status === 503 || r.status === 0
      ? "Your teacher didn't answer. Your answer is still here — try Check again."
      : r.status === 409 ? "That was already checked." : "Something went wrong. Try again.";
    if (r.status === 409) refresh();
  };
  const post = async (what: "hint" | "skip") => {
    await safeApi("POST", `/api/exercises/${ex.id}/${what}`);
    refresh();
  };

  const history = ex.history.map((a: any) => h("div", { class: `attempt ${a.verdict}` },
    h("p", { class: "mine" }, a.text),
    h("p", {}, a.feedback),
    a.next_prompt ? h("p", { class: "nudge" }, a.next_prompt) : null));

  return h("section", { class: "card exercise" },
    h("p", {}, s.intro),
    h("p", { class: "quote" }, h("span", { class: "muted" }, "You wrote: "), h("q", {}, ex.quote)),
    s.example && ex.kind === "mechanical" ? h("p", { class: "example" }, "✅ ", s.example) : null,
    h("p", { class: "task-line" }, "🎯 ", s.task),
    ...s.hints.map((t: string, i: number) => h("p", { class: "hint" }, `Hint ${i + 1}: `, t)),
    s.example && ex.kind === "thinking" ? h("p", { class: "example" }, "Here's a similar example (about something else): ", s.example) : null,
    ...history,
    input,
    status,
    h("div", { class: "row" },
      ex.hint_level < 3 ? h("button", { class: "btn secondary", onclick: () => post("hint") }, "More help") : null,
      ex.status === "offer_skip" ? h("button", { class: "btn secondary", onclick: () => post("skip") }, "Skip for now") : null,
      h("button", { class: "btn", onclick: (e: Event) => check(e.target as HTMLButtonElement) }, "Check my answer")));
}

// ---- rewrite -------------------------------------------------------------------------

async function reviseView(id: number): Promise<void> {
  const v = await loadEssay(id);
  if (!v) return;
  const e = v.essay;
  const goals = (v.exercises as any[]).map((x) => h("li", {}, x.quote ? `${x.skill.replace(/_/g, " ")} — “${x.quote}”` : x.skill));
  const words = h("span", { class: "words" }, "");
  const saveState = h("span", { class: "save" }, SAVE_LABEL.saved);
  const editor = makeEditor({
    essayId: id, phase: "revision", text: e.revision_text ?? e.draft_text, rev: e.revision_rev,
    startedAt: Date.now(),
    onWords: (n) => (words.textContent = `${n} words`),
    onState: (s) => (saveState.textContent = SAVE_LABEL[s]),
  });
  cleanups.push(editor.stop);
  const submit = async (btn: HTMLButtonElement) => {
    btn.disabled = true;
    if (!(await editor.draft.flush())) {
      btn.disabled = false;
      return message("Not saved yet", "Check the Wi-Fi, then try again.", ["OK", () => reviseView(id)]);
    }
    const r = await safeApi("POST", `/api/essays/${id}/revision/submit`, { rev: editor.draft.rev });
    if (!r.ok) {
      btn.disabled = false;
      if (r.status === 409) return reviseView(id);
      return message("Couldn't hand in yet", "Your writing is safe on this iPad. Check the Wi-Fi and try again.", ["OK", () => reviseView(id)]);
    }
    editor.draft.clearLocal();
    sessionStorage.setItem(SHOW_COMPARE, String(id));
    route();
  };
  mount(header(`Improve: ${e.title}`, saveState, words),
    h("main", { class: "write" },
      h("p", { class: "lead" }, "Now make your whole piece better. Use what you just practised — fix the same kinds of things everywhere, not just in one sentence. Take your time. ⏳"),
      h("div", { class: "card" }, h("h3", {}, "What to work on"), h("ul", {}, ...goals)),
      h("details", {}, h("summary", {}, "Show my first draft"), h("div", { class: "essay-text" }, e.draft_text)),
      h("p", { class: "editor-label" }, "Your improved writing:"),
      editor.el,
      h("div", { class: "row end" },
        h("button", { class: "btn", onclick: (ev: Event) => submit(ev.target as HTMLButtonElement) }, "Hand in my improved writing"))));
}

// ---- done ----------------------------------------------------------------------------

async function doneView(t: any): Promise<void> {
  const weekDone = t.mode === "week_done";
  const parts: Node[] = [
    h("h2", {}, weekDone ? "This week's writing is all done! 🎉" : "Great work today! 🎉"),
    weekChips(t.week),
  ];
  if (t.last_essay_id) {
    const r = await safeApi("GET", `/api/essays/${t.last_essay_id}`);
    if (r.ok && r.data.compare) parts.push(compareBlock(r.data));
  }
  parts.push(h("p", { class: "lead" }, weekDone ? "Enjoy your break. See you next week!" : "See you next time!"));
  mount(h("main", { class: "center" }, ...parts));
}

async function compareView(id: number): Promise<void> {
  const r = await safeApi("GET", `/api/essays/${id}`);
  if (!r.ok || !r.data.compare) return route();
  mount(h("main", { class: "center" }, h("h2", {}, "Well done for improving your writing! 🎉"),
    compareBlock(r.data), h("button", { class: "btn", onclick: route }, "Continue")));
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
