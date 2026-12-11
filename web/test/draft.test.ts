import { describe, expect, it } from "vitest";
import { blockPaste, DraftSync, SaveResult, wordCount } from "../src/draft";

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
});

describe("wordCount", () => {
  it("counts words including contractions", () => {
    expect(wordCount("  It's a dog-friendly park. ")).toBe(4);
    expect(wordCount("")).toBe(0);
  });
});
