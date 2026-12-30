import { describe, expect, it } from "vitest";
import { blockPaste, DraftSync, lostText, SaveResult, wordCount } from "../src/draft";
import { makeEditor } from "../src/editor";

function memStorage(): Storage {
  const m = new Map<string, string>();
  return {
    get length() { return m.size; },
    clear: () => m.clear(),
    getItem: (k) => (m.has(k) ? m.get(k)! : null),
    key: (i) => [...m.keys()][i] ?? null,
    removeItem: (k) => void m.delete(k),
    setItem: (k, v) => void m.set(k, v),
  };
}

describe("DraftSync", () => {
  it("saves_locally_before_network", async () => {
    const storage = memStorage();
    let calls = 0;
    const d = new DraftSync({
      key: "e1", serverText: "", serverRev: 0, storage,
      save: async () => { calls++; return { kind: "offline" }; },
    });
    d.setText("Once upon a time");
    expect(JSON.parse(storage.getItem("e1")!).text).toBe("Once upon a time");
    await d.tick();
    expect(calls).toBe(1);
    expect(d.state).toBe("offline");
    // after a refresh, the unsynced local copy wins over the older server copy
    const again = new DraftSync({ key: "e1", serverText: "", serverRev: 0, storage,
      save: async (_t, rev) => ({ kind: "ok", rev: rev + 1 }) });
    expect(again.text).toBe("Once upon a time");
    await again.tick();
    expect(again.state).toBe("saved");
    expect(again.rev).toBe(1);
  });

  it("conflict_keeps_both_versions", async () => {
    const storage = memStorage();
    const seen: string[][] = [];
    const d = new DraftSync({
      key: "e2", serverText: "a", serverRev: 1, storage,
      save: async (): Promise<SaveResult> => ({ kind: "conflict", serverText: "server copy", serverRev: 3 }),
      onConflict: (mine, server) => seen.push([mine, server]),
    });
    d.setText("tablet copy");
    await d.tick();
    expect(seen).toEqual([["tablet copy", "server copy"]]);
    expect(d.text).toBe("tablet copy");
    d.resolve("mine");
    expect(d.rev).toBe(3);
    expect(d.state).toBe("unsaved");
  });

  it("refresh_after_server_moved_on_asks_instead_of_overwriting", () => {
    const storage = memStorage();
    storage.setItem("e3", JSON.stringify({ text: "old local", baseRev: 1 }));
    const seen: string[][] = [];
    const d = new DraftSync({ key: "e3", serverText: "newer server", serverRev: 4, storage,
      save: async () => ({ kind: "ok", rev: 5 }), onConflict: (m, s) => seen.push([m, s]) });
    d.start();
    expect(seen).toEqual([["old local", "newer server"]]);
    d.resolve("server");
    expect(d.text).toBe("newer server");
  });

  it("text typed during a save stays dirty", async () => {
    let release: (r: SaveResult) => void = () => {};
    const d = new DraftSync({ key: "e4", serverText: "", serverRev: 0, storage: memStorage(),
      save: () => new Promise((res) => { release = res; }) });
    d.setText("one");
    const p = d.tick();
    d.setText("one two");
    release({ kind: "ok", rev: 1 });
    await p;
    expect(d.state).toBe("unsaved");
  });
});

describe("paste blocking", () => {
  it("paste_blocked_and_counted", () => {
    const ta = document.createElement("textarea");
    const stats = { attempts: 0, chars: 0 };
    blockPaste(ta, stats);
    const ev = new Event("paste", { cancelable: true }) as ClipboardEvent;
    Object.defineProperty(ev, "clipboardData", { value: { getData: () => "copied words here" } });
    ta.dispatchEvent(ev);
    expect(ev.defaultPrevented).toBe(true);
    expect(stats).toEqual({ attempts: 1, chars: 17 });
  });

  function box(value: string) {
    const ta = document.createElement("textarea");
    ta.value = value;
    const stats = { attempts: 0, chars: 0 };
    blockPaste(ta, stats);
    const paste = (text: string) => {
      const ev = new Event("paste", { cancelable: true }) as ClipboardEvent;
      Object.defineProperty(ev, "clipboardData", { value: { getData: () => text } });
      ta.dispatchEvent(ev);
      return ev.defaultPrevented;
    };
    const beforeinput = (data: string | null) => {
      const ev = new InputEvent("beforeinput", { cancelable: true, inputType: "insertFromPaste", data });
      ta.dispatchEvent(ev);
      return ev.defaultPrevented;
    };
    return { ta, stats, paste, beforeinput };
  }

  it("own_text_can_be_pasted_back_after_a_cut", () => {
    const { ta, stats, paste, beforeinput } = box("My dog is brave.\nHe saved me.");
    ta.select();
    ta.dispatchEvent(new Event("cut"));
    ta.value = "";
    expect(paste("My dog is brave.\r\nHe saved me.")).toBe(false);
    expect(beforeinput(null)).toBe(false); // the browser's own follow-up to that paste
    expect(stats).toEqual({ attempts: 0, chars: 0 });
  });

  it("other_text_stays_blocked_after_a_cut", async () => {
    const { ta, stats, paste, beforeinput } = box("My dog is brave.");
    ta.setSelectionRange(3, 6);
    ta.dispatchEvent(new Event("copy"));
    expect(paste("dog")).toBe(false);
    expect(beforeinput("dog")).toBe(false);
    expect(beforeinput("A page of text right behind it")).toBe(true); // one paste, one pass
    expect(paste("dog")).toBe(false);
    await new Promise((r) => setTimeout(r, 5));
    expect(beforeinput("A whole essay from a website")).toBe(true);
    expect(paste("dog food from a website")).toBe(true);
    expect(paste("")).toBe(true);
    expect(stats.attempts).toBe(4);
  });

  it("nothing_selected_does_not_open_the_door", () => {
    const { ta, paste } = box("My dog is brave.");
    ta.setSelectionRange(2, 2);
    ta.dispatchEvent(new Event("copy"));
    expect(paste("")).toBe(true);
    expect(paste(" ")).toBe(true);
  });
});

describe("writing that disappears", () => {
  const PIECE = "My dog is brave and kind. ".repeat(5);

  it("small_pieces_and_small_cuts_are_left_alone", () => {
    expect(lostText("one two three", "")).toBe(false);
    expect(lostText(PIECE, PIECE.slice(0, 100))).toBe(false);
    expect(lostText(PIECE, "My dog is brave.")).toBe(true);
    expect(lostText(PIECE, " ")).toBe(true);
  });

  function open(phase: "draft" | "revision", text = PIECE, kept = PIECE) {
    const ed = makeEditor({ essayId: 1, phase, text, kept, rev: 0, startedAt: Date.now() });
    ed.stop();
    const note = ed.el.querySelector(".lost") as HTMLElement;
    const buttons = [...note.querySelectorAll("button")];
    const type = (s: string) => { ed.textarea.value = s; ed.textarea.dispatchEvent(new Event("input")); };
    return { ed, note, buttons, type };
  }

  it("offers_the_longest_text_back", () => {
    localStorage.clear();
    const { ed, note, buttons, type } = open("draft");
    expect(note.hidden).toBe(true);
    type(PIECE + "He saved me.");
    type(" ");
    expect(note.hidden).toBe(false);
    buttons[0].click();
    expect(ed.textarea.value).toBe(PIECE + "He saved me.");
    expect(ed.draft.text).toBe(PIECE + "He saved me.");
    expect(note.hidden).toBe(true);
  });

  it("rewriting_on_purpose_silences_it_until_text_goes_missing_again", () => {
    localStorage.clear();
    const { ed, note, buttons, type } = open("draft", "Cats.", PIECE);
    expect(note.hidden).toBe(false); // still offered after a reload
    expect(ed.shortOk()).toBe(false);
    buttons[1].click();
    expect(note.hidden).toBe(true);
    expect(ed.shortOk()).toBe(true);
    type("Cats are calm and clever. ".repeat(5));
    type("");
    expect(note.hidden).toBe(false);
    expect(ed.shortOk()).toBe(false);
  });

  it("nothing_changes_while_handing_in", () => {
    localStorage.clear();
    const { ed, note, buttons, type } = open("draft");
    type("My dog.");
    ed.lock(true);
    buttons[0].click();
    expect(ed.textarea.readOnly).toBe(true);
    expect(ed.textarea.value).toBe("My dog.");
    ed.lock(false);
    buttons[0].click();
    expect(ed.textarea.value).toBe(PIECE);
    expect(note.hidden).toBe(true);
  });

  it("asks_once_each_time_the_writing_disappears", () => {
    localStorage.clear();
    const { ed, buttons, type } = open("revision");
    expect(ed.askIfLost()).toBe(false);
    for (let i = 0; i < 2; i++) {
      type("My dog.");
      expect(ed.askIfLost()).toBe(true);
      expect(ed.askIfLost()).toBe(false); // seen it: the next press goes ahead
      buttons[0].click();
      expect(ed.askIfLost()).toBe(false);
    }
  });

  it("counts_words_the_way_the_server_does", () => {
    localStorage.clear();
    const { ed, buttons, type } = open("draft");
    type("cat/dog/cat/dog ".repeat(10));
    buttons[0].click();
    expect(ed.textarea.value).toBe(PIECE);
  });

  it("a_revision_can_only_be_put_back", () => {
    localStorage.clear();
    expect(open("revision").buttons.length).toBe(1);
  });
});

describe("wordCount", () => {
  it("counts words including contractions", () => {
    expect(wordCount("  It's a dog-friendly park. ")).toBe(4);
    expect(wordCount("")).toBe(0);
  });
});
