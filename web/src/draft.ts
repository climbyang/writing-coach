// Draft keeping: every keystroke goes to localStorage first, then a periodic tick syncs to
// the server with the revision number it was based on. A conflict is never resolved
// silently: both versions go to onConflict and the writer chooses.

export type SaveResult =
  | { kind: "ok"; rev: number }
  | { kind: "conflict"; serverText: string; serverRev: number }
  | { kind: "closed" }
  | { kind: "offline" };

export type SaveFn = (text: string, rev: number) => Promise<SaveResult>;

export interface DraftOptions {
  key: string;
  serverText: string;
  serverRev: number;
  save: SaveFn;
  storage?: Storage;
  onState?: (state: DraftState) => void;
  onConflict?: (mine: string, server: string) => void;
}

export type DraftState = "saved" | "saving" | "unsaved" | "offline" | "closed" | "conflict";

interface Stored {
  text: string;
  baseRev: number;
}

export class DraftSync {
  text: string;
  rev: number;
  state: DraftState = "saved";
  private dirty = false;
  private inflight = false;
  private pendingServer: { text: string; rev: number } | null = null;
  private readonly storage: Storage;

  constructor(private readonly opts: DraftOptions) {
    this.storage = opts.storage ?? window.localStorage;
    this.text = opts.serverText;
    this.rev = opts.serverRev;
    const local = this.readLocal();
    if (local && local.text !== opts.serverText) {
      if (local.baseRev === opts.serverRev) {
        // Typed offline or before a refresh: the local copy is newer than the server's.
        this.text = local.text;
        this.dirty = true;
        this.state = "unsaved";
      } else {
        this.pendingServer = { text: opts.serverText, rev: opts.serverRev };
        this.text = local.text;
        this.state = "conflict";
      }
    }
  }

  /** Call after construction, once the UI can show a choice. */
  start(): void {
    if (this.pendingServer) {
      this.opts.onConflict?.(this.text, this.pendingServer.text);
    }
  }

  setText(text: string): void {
    if (text === this.text) return;
    this.text = text;
    this.dirty = true;
    this.writeLocal();
    if (this.state !== "conflict" && this.state !== "closed") this.setState("unsaved");
  }

  /** Resolve a conflict: keep what is on this tablet, or take the server's copy. */
  resolve(keep: "mine" | "server"): void {
    const server = this.pendingServer;
    if (!server) return;
    this.pendingServer = null;
    this.rev = server.rev;
    if (keep === "server") {
      this.text = server.text;
      this.dirty = false;
    } else {
      this.dirty = true;
    }
    this.writeLocal();
    this.setState(this.dirty ? "unsaved" : "saved");
  }

  async tick(): Promise<void> {
    if (!this.dirty || this.inflight || this.pendingServer || this.state === "closed") return;
    this.inflight = true;
    const text = this.text;
    this.setState("saving");
    let result: SaveResult;
    try {
      result = await this.opts.save(text, this.rev);
    } catch {
      result = { kind: "offline" };
    }
    this.inflight = false;
    if (result.kind === "ok") {
      this.rev = result.rev;
      if (this.text === text) this.dirty = false;
      this.writeLocal();
      this.setState(this.dirty ? "unsaved" : "saved");
    } else if (result.kind === "conflict") {
      this.pendingServer = { text: result.serverText, rev: result.serverRev };
      this.setState("conflict");
      this.opts.onConflict?.(this.text, result.serverText);
    } else if (result.kind === "closed") {
      this.setState("closed");
    } else {
      this.setState("offline");
    }
  }

  /** Save now and report whether everything typed reached the server. */
  async flush(): Promise<boolean> {
    // A save already in flight may finish with the text still dirty: wait for it, then save.
    for (let i = 0; i < 100 && this.inflight; i++) await new Promise((r) => setTimeout(r, 100));
    await this.tick();
    return !this.dirty && !this.inflight && !this.pendingServer;
  }

  clearLocal(): void {
    this.storage.removeItem(this.opts.key);
  }

  private setState(s: DraftState): void {
    this.state = s;
    this.opts.onState?.(s);
  }

  private readLocal(): Stored | null {
    try {
      const raw = this.storage.getItem(this.opts.key);
      return raw ? (JSON.parse(raw) as Stored) : null;
    } catch {
      return null;
    }
  }

  private writeLocal(): void {
    const value: Stored = { text: this.text, baseRev: this.rev };
    try {
      this.storage.setItem(this.opts.key, JSON.stringify(value));
    } catch {
      /* storage full or disabled: the server copy is still kept */
    }
  }
}

export function wordCount(text: string): number {
  const m = text.trim().match(/[A-Za-z0-9À-ɏ'’-]+/g);
  return m ? m.length : 0;
}

const MIN_KEPT = 0.6;
const WORTH_KEEPING = 20;

/** Length as the server measures it when it decides which text to keep. */
export function spacedWords(s: string): number {
  return s.split(/\s+/).filter(Boolean).length;
}

/** Whether most of the writing is gone. The server applies the same rule at hand-in. */
export function lostText(kept: string, now: string): boolean {
  const full = spacedWords(kept);
  return full >= WORTH_KEEPING && spacedWords(now) < MIN_KEPT * full;
}

export interface PasteStats {
  attempts: number;
  chars: number;
}

export const PASTE_NOTE =
  "You can only paste words you cut or copied from this box. Type your own words — you've got this! ✏️";

/** Block paste and drop into a text area, counting attempts and their length only. Words cut
 *  or copied from the same box may come back, or cutting them would destroy the writing. */
export function blockPaste(el: HTMLTextAreaElement, stats: PasteStats, onBlocked?: () => void): void {
  const squash = (s: string) => s.trim().replace(/\s+/g, " ");
  const own = new Set<string>();
  const isOwn = (s: string) => own.has(squash(s));
  const remember = () => {
    const clip = squash(el.value.slice(el.selectionStart, el.selectionEnd));
    if (clip) own.add(clip);
  };
  el.addEventListener("cut", remember);
  el.addEventListener("copy", remember);
  let allowed = false; // an accepted paste event is followed at once by its beforeinput
  const block = (e: Event, len: number) => {
    e.preventDefault();
    stats.attempts += 1;
    stats.chars += len;
    onBlocked?.();
  };
  el.addEventListener("paste", (e) => {
    const text = (e as ClipboardEvent).clipboardData?.getData("text") ?? "";
    if (!isOwn(text)) return block(e, text.length);
    allowed = true;
    setTimeout(() => (allowed = false), 0);
  });
  el.addEventListener("drop", (e) => {
    const ev = e as DragEvent;
    block(e, ev.dataTransfer?.getData("text")?.length ?? 0);
  });
  el.addEventListener("beforeinput", (e) => {
    const ev = e as InputEvent;
    if (ev.inputType === "insertFromPaste" && (allowed || isOwn(ev.data ?? ""))) {
      allowed = false;
      return;
    }
    if (ev.inputType === "insertFromPaste" || ev.inputType === "insertFromDrop") {
      // Some iPad keyboards paste without a paste event.
      block(e, ev.data?.length ?? 0);
    }
  });
}
