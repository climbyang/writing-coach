// A writing box wired to DraftSync: local-first saving, periodic server sync, paste
// blocking, per-minute word counts, and a conflict chooser that never drops either copy.

import { safeApi } from "./api";
import { h } from "./dom";
import { blockPaste, DraftState, DraftSync, lostText, PASTE_NOTE, PasteStats, SaveResult, spacedWords, wordCount } from "./draft";

export interface EditorOptions {
  essayId: number;
  phase: "draft" | "revision";
  text: string;
  rev: number;
  kept: string; // the fullest version known, offered back if most of the text disappears
  startedAt: number; // ms epoch, for minute buckets
  onWords?: (n: number) => void;
  onState?: (s: DraftState) => void;
}

export interface Editor {
  el: HTMLElement;
  textarea: HTMLTextAreaElement;
  draft: DraftSync;
  /** The writer said a much shorter text is on purpose. */
  shortOk: () => boolean;
  /** Point at the offer to put the writing back; false when there is nothing to ask or the
   *  writer has already been asked since the text disappeared. */
  askIfLost: () => boolean;
  /** Hold the text still while it is being handed in. */
  lock: (on: boolean) => void;
  /** Show the offer to put the writing back, e.g. after the server refused a hand-in. */
  showLost: () => void;
  stop: () => void;
}

const SYNC_MS = 3000;
const MAX_CHARS = 20000; // the server refuses to save more

export function makeEditor(o: EditorOptions): Editor {
  const path = o.phase === "draft" ? "draft" : "revision";
  const save = async (text: string, rev: number): Promise<SaveResult> => {
    const r = await safeApi("PUT", `/api/essays/${o.essayId}/${path}`, { text, rev });
    if (r.ok) return { kind: "ok", rev: r.data.rev };
    if (r.status === 409 && r.data?.error === "conflict") {
      return { kind: "conflict", serverText: r.data.server_text, serverRev: r.data.server_rev };
    }
    if (r.status === 409) return { kind: "closed" };
    return { kind: "offline" };
  };

  const textarea = h("textarea", {
    class: "writing-box",
    maxlength: String(MAX_CHARS),
    spellcheck: false,
    autocomplete: "off",
    autocorrect: "off",
    autocapitalize: "off",
    "aria-label": o.phase === "draft" ? "Your writing" : "Your improved writing",
  }) as HTMLTextAreaElement;
  // Attributes the DOM typings do not know about must be set as attributes.
  textarea.setAttribute("autocorrect", "off");
  textarea.setAttribute("autocapitalize", "off");
  textarea.setAttribute("spellcheck", "false");

  const conflictBox = h("div", { class: "conflict", hidden: true });
  const pasteNote = h("p", { class: "paste-note", hidden: true }, PASTE_NOTE);

  const draft = new DraftSync({
    key: `wc:${o.essayId}:${o.phase}`,
    serverText: o.text,
    serverRev: o.rev,
    save,
    onState: (s) => o.onState?.(s),
    onConflict: (mine, server) => {
      conflictBox.replaceChildren(
        h("p", {}, "This writing was changed somewhere else. Which version do you want to keep?"),
        h("div", { class: "conflict-pair" },
          h("div", {}, h("h4", {}, "On this iPad"), h("pre", {}, mine)),
          h("div", {}, h("h4", {}, "Saved on the server"), h("pre", {}, server))),
        h("div", { class: "row" },
          h("button", { class: "btn", onclick: () => choose("mine") }, "Keep this iPad's"),
          h("button", { class: "btn secondary", onclick: () => choose("server") }, "Keep the saved one")),
      );
      conflictBox.hidden = false;
    },
  });
  const choose = (keep: "mine" | "server") => {
    draft.resolve(keep);
    textarea.value = draft.text;
    conflictBox.hidden = true;
    changed();
  };

  let kept = o.kept;
  let rewriting = false;
  let asked = false;
  const lostBox = h("div", { class: "confirm lost", hidden: true },
    h("p", {}, "Most of your writing has gone from the box. Do you want it back?"),
    h("div", { class: "row" },
      h("button", { class: "btn", onclick: () => {
        textarea.value = kept;
        draft.setText(kept);
        lostBox.hidden = true;
        changed();
      } }, "Put my writing back"),
      o.phase === "draft" ? h("button", { class: "btn secondary", onclick: () => {
        kept = textarea.value;
        rewriting = true;
        lostBox.hidden = true;
      } }, "No, I'm writing it again") : null));
  const changed = () => {
    if (spacedWords(textarea.value) >= spacedWords(kept)) kept = textarea.value;
    lostBox.hidden = !lostText(kept, textarea.value);
    if (lostBox.hidden) asked = false;
    o.onWords?.(wordCount(textarea.value));
  };

  textarea.value = draft.text;
  const stats: PasteStats = { attempts: 0, chars: 0 };
  blockPaste(textarea, stats, () => {
    pasteNote.hidden = false;
    window.setTimeout(() => (pasteNote.hidden = true), 4000);
  });
  textarea.addEventListener("input", () => {
    draft.setText(textarea.value);
    changed();
  });
  textarea.addEventListener("blur", () => void draft.tick());
  changed();

  const sync = window.setInterval(() => void draft.tick(), SYNC_MS);
  let lastMinute = -1;
  const report = window.setInterval(() => {
    const minute = Math.floor((Date.now() - o.startedAt) / 60000);
    if (minute === lastMinute || minute < 0) return;
    lastMinute = minute;
    void safeApi("POST", `/api/essays/${o.essayId}/minutes`, {
      phase: o.phase, minute, words: wordCount(textarea.value),
      paste_attempts: stats.attempts, paste_chars: stats.chars,
    });
  }, 15000);
  const flushOnHide = () => {
    if (document.visibilityState === "hidden") void draft.tick();
  };
  document.addEventListener("visibilitychange", flushOnHide);

  draft.start();
  return {
    el: h("div", { class: "editor" }, conflictBox, lostBox, pasteNote, textarea),
    textarea,
    draft,
    shortOk: () => rewriting && lostBox.hidden,
    askIfLost: () => {
      if (lostBox.hidden || asked) return false;
      asked = true;
      lostBox.scrollIntoView?.({ block: "center" });
      return true;
    },
    lock: (on) => {
      textarea.readOnly = on;
      lostBox.querySelectorAll("button").forEach((b) => (b.disabled = on));
    },
    showLost: () => {
      lostBox.hidden = false;
      lostBox.scrollIntoView({ block: "center" });
    },
    stop: () => {
      window.clearInterval(sync);
      window.clearInterval(report);
      document.removeEventListener("visibilitychange", flushOnHide);
    },
  };
}
