/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.
// Multiplexer WP4 + WP5 — ReadingPaneRenderer (master-detail parity, 2026-06-10).
//
// DOM owner for the master-detail Reading Pane. ReadingPaneStore holds the pure
// logical state; this renderer owns every DOM-coupled concern:
//
//   - open/close/back/bust-out pane chrome                  (WP4)
//   - console pop-out to its own page, /app/console         (row 27760534)
//   - abstract markdown rendering + doc-link iframe embed   (WP4)
//   - parent-owned iframe link interception                 (WP4)
//   - abstract-indicator click → pane (+ second-click toggle-closed)  (WP4)
//   - doc-link click delegation → pane                      (WP4)
//   - draggable splitter + persisted split ratio            (WP4)
//   - toolbar centering (--toolbar-center-x)                (WP4)
//   - center-column scroll-position preservation            (WP4)
//   - layout-mode toggle (vertical ⇄ horizontal)            (WP4)
//   - action-required widget lifted into the pane @50/50    (WP5)
//     into its own slot above the body, so the abstract or document stays
//     visible below the card                                (row 0c23fb54)
//
// Ports `notifications.js:10889-11496` semantics into the multiplexer
// store/renderer split. The renderer pushes user gestures + AR-store changes
// INTO the store; the store emits `store_reading_pane_changed`; the renderer
// repaints in `applyState()`. Event-driven only — no RAF, no polling.

import type { EventBus } from "../shared/EventBus";
import type {
  ContentPaneEntry,
  LayoutMode,
  PaneContent,
  ReadingPaneChangeKind,
  StoreActionRequiredChangedPayload,
  StoreReadingPaneChangedPayload,
} from "../shared/types";
import { html } from "./html";
import { renderMarkdown } from "./markdown";
import { countLiveActionRequired } from "../stores/ActionRequiredStore";
import { normalizeDocLinkHref, isDocLinkHref, isPaneResidentAnchor, DOC_LINK_PREFIX } from "./docLink";
import { handleApproveLinkClick, handleApprovePriorityLinkClick, handleBatchApproveLinkClick, handleBatchViewLinkClick, handleViewLinkClick, observeApproveLinks, type ApproveSender, type TaskReader } from "./approveLink";
import { isNewTabAnchor } from "../../shared/doc-new-tab-link.js";
import { paneTitle } from "../../shared/pane-title.js";
import { initCardSplitter } from "../../shared/card-splitter.js";
import { buildConsolePageHref } from "../console/consolePageUrl";
import { bindPodcastLinks } from "./podcastLinks";
import { scrollByDelta } from "./keepPlace";

// Store changes that do not move the reading stack, so the body keeps what it shows: leaving the
// console, and the action-required card arriving or leaving (row 0c23fb54). A repaint would
// reload a document's iframe.
const UNCHANGED_ENTRY_KINDS: ReadonlySet<ReadingPaneChangeKind | null> = new Set<ReadingPaneChangeKind | null>( [ "console-closed", "ar-enter", "ar-exit" ] );

/**
 * The slice of the reading pane store the renderer drives.
 *
 * It is the layout, split ratio, current entry, open and back state, and the calls that change them.
 * It also carries the action-required, abstract and console state and the pane content.
 */
export interface ReadingPaneStoreLike {
  getLayoutMode(): LayoutMode;
  getSplitRatio(): number;
  currentEntry(): ContentPaneEntry | null;
  isPaneOpen(): boolean;
  isActionRequiredInPane(): boolean;
  canGoBack(): boolean;
  isAbstractShown(abstract: string): boolean;
  open(type: ContentPaneEntry["type"], payload: string, title: string): boolean;
  close(): void;
  back(): boolean;
  toggleLayoutMode(): LayoutMode;
  setSplitRatio(ratio: number): void;
  enterActionRequiredPane(): boolean;
  exitActionRequiredPane(): boolean;
  getPaneContent(): PaneContent;
  consoleTitle(): string | null;
  showReading(): boolean;
}

/**
 * The state of one action-required item.
 *
 * The store keeps finished items in a terminal state, so the pane counts only pending, submitting and failed ones.
 */
export interface ActionRequiredItemLike {
  state: string;
}
/** The slice of the action-required store the pane counts from: its list. */
export interface ActionRequiredCountLike {
  list(): ReadonlyArray<ActionRequiredItemLike>;
}

/**
 * The slice of the window the pane uses to open a tab.
 *
 * It is `open`, called for the bust-out page, doc links and the console pop-out.
 */
export interface WindowLike {
  open(url?: string, target?: string, features?: string): WindowDocLike | null;
}
/** The document of a window opened for bust-out: it can be opened, written and closed. */
export interface WindowDocLike {
  document: {
    open(): void;
    write(html: string): void;
    close(): void;
  };
}

/**
 * The master-detail reading pane: chrome, content, splitter and layout toggle.
 *
 * `mount` takes the `.content-shell` root and finds `.left-column` under it. The content pane, its buttons, the layout toggle and the doc-roots toggle are found by id on the document.
 */
export interface ReadingPaneRenderer {
  /** Attach to the `.content-shell` root (must contain the full pane DOM). */
  mount( root: HTMLElement ): void;
  /** Detach: unsubscribe + remove DOM listeners owned by this renderer. */
  unmount(): void;
  /** Test helper — synchronously repaint from current store state. */
  forceRenderForTesting(): void;
}

/**
 * Options for `createReadingPaneRenderer`.
 *
 * The bus and the two stores are required. Without `consoleSeat`, bust-out stays disabled while the console shows.
 */
export interface ReadingPaneRendererOptions {
  eventBus : EventBus;
  stores   : {
    readingPane    : ReadingPaneStoreLike;
    actionRequired : ActionRequiredCountLike;
  };
  /** Bust-out target window (defaults to the global `window`). */
  windowRef? : WindowLike;
  /**
   * Row 27760534 — the seat whose console the pane is showing, for the console pop-out. Without
   * it the pane cannot name a seat, so bust-out stays disabled while the console shows.
   */
  consoleSeat? : () => string | null;
  /** The sender behind a one-click approve link; without it, approve links are left alone. */
  approveSender? : ApproveSender;
  /** Reads a row for a card's 📄 link and for the redraw check; without it both are off. */
  taskReader? : TaskReader;
  /** The abstract tooltip for the 📄 link in vertical layout. */
  tooltip? : { showFor( anchor: Element, abstract: string ): void };
}

/**
 * The doc viewer's roots page: `/app/docs` with no `path` query.
 *
 * A bare visit lists every scope the live scope API returns.
 */
export const DOC_ROOTS_HREF = "/app/docs";
const NAV_OFFSET_PX      = 100;   // nav strip height (legacy `:11140`)
const TITLE_MAX          = 60;
const BUSTOUT_BASE_CSS   =
  "body{max-width:900px;margin:0 auto;padding:24px 28px;font-size:14px;line-height:1.6;color:#212529;}";

interface ScrollAnchor { el: Element; top: number; }

/**
 * Paints the reading pane and wires its buttons, splitter and scroll anchoring.
 *
 * Reads state from the reading pane store and the action-required count.
 */
class ReadingPaneRendererImpl implements ReadingPaneRenderer {
  private readonly bus            : EventBus;
  private readonly store          : ReadingPaneStoreLike;
  private readonly actionRequired : ActionRequiredCountLike;
  private readonly win            : WindowLike;
  private readonly consoleSeat    : ( () => string | null ) | null;
  private readonly approveSender  : ApproveSender | null;
  private readonly taskReader     : TaskReader | null;
  private readonly tooltip        : { showFor( anchor: Element, abstract: string ): void } | null;
  private stopApproveWatch        : ( () => void ) | null = null;
  private readonly unsubscribers  : Array<() => void> = [];

  private mounted   : boolean = false;
  private root      : HTMLElement | null = null;
  // Pane DOM — assigned (non-null) at mount after the existence checks.
  private shell     !: HTMLElement;
  private leftColumn!: HTMLElement;
  private pane      !: HTMLElement;
  private body      !: HTMLElement;
  // Row 0c23fb54: the lifted action-required card sits here, above the body.
  private arSlot    !: HTMLElement;
  private titleEl   !: HTMLElement;
  private backBtn   !: HTMLButtonElement;
  private closeBtn  !: HTMLButtonElement;
  private bustBtn   !: HTMLButtonElement;
  private splitter  !: HTMLElement;
  private unbindCardSplitter: (() => void) | null = null;
  private toggleBtn !: HTMLButtonElement;
  private rootsBtn  !: HTMLButtonElement;
  // Row 27760534 — the console's host, shown INSTEAD of the body while the pane's content
  // is "console". Optional: a page without it simply never shows a console.
  private consoleMount : HTMLElement | null = null;

  // AR lift bookkeeping (WP5) — DOM refs live here, not in the store.
  private arSection    : HTMLElement | null = null;
  private arHomeParent : Node | null = null;
  private arHomeNext   : Node | null = null;

  // Bound listeners (stable refs for add/removeEventListener symmetry).
  private onToggleClick    !: () => void;
  private onRootsClick     !: () => void;
  private onCloseClick     !: () => void;
  private onBackClick      !: () => void;
  private onBustClick      !: () => void;
  private onSplitterDown   !: ( ev: MouseEvent ) => void;
  private onDocClick       !: ( ev: MouseEvent ) => void;
  // Play Here and Download on a finished podcast card (row 4bf48f78); the unbinder for unmount.
  private unbindPodcast    : ( () => void ) | null = null;
  // Drag-session listeners (attached/detached per drag).
  private onDragMove       : ( ( ev: MouseEvent ) => void ) | null = null;
  private onDragUp         : ( () => void ) | null = null;
  private dragging         : boolean = false;

  /**
   * Stores the event bus, reading pane store, action-required count and window.
   */
  constructor( opts: ReadingPaneRendererOptions ) {
    this.bus            = opts.eventBus;
    this.store          = opts.stores.readingPane;
    this.actionRequired = opts.stores.actionRequired;
    /* c8 ignore next */ // default-arg fallback to global window; tests always inject windowRef.
    this.win            = opts.windowRef ?? ( globalThis as unknown as { window: WindowLike } ).window;
    this.consoleSeat    = opts.consoleSeat ?? null;
    this.approveSender  = opts.approveSender ?? null;
    this.taskReader     = opts.taskReader ?? null;
    this.tooltip        = opts.tooltip ?? null;
  }

  // -------------------------------------------------------------------------
  // Mount / unmount
  // -------------------------------------------------------------------------

  /**
   * Attaches the renderer to the content shell and subscribes to store changes.
   *
   * Finds its pane elements by selector and ID.
   * Throws if already mounted or a required element is missing. Paints the initial state.
   */
  mount( root: HTMLElement ): void {
    if (this.mounted) throw new Error("ReadingPaneRenderer.mount: already mounted");

    // `root` IS the `.content-shell` (boot mounts us on it); the rest are
    // descendants (left column, splitter, pane) or global ids (#content-pane*).
    this.shell      = root;
    this.leftColumn = req(root, ".left-column");
    this.pane       = reqId("content-pane");
    this.body       = reqId("content-pane-body");
    this.arSlot     = reqId("content-pane-action-slot");
    this.titleEl    = reqId("content-pane-title");
    this.backBtn    = reqId<HTMLButtonElement>("content-pane-back");
    this.closeBtn   = reqId<HTMLButtonElement>("content-pane-close");
    this.bustBtn    = reqId<HTMLButtonElement>("content-pane-bustout");
    this.splitter   = reqId("content-pane-splitter");
    this.toggleBtn  = reqId<HTMLButtonElement>("layout-mode-toggle");
    this.rootsBtn   = reqId<HTMLButtonElement>("doc-roots-toggle");
    this.consoleMount = document.getElementById("session-transcript-mount");

    this.root    = root;
    this.mounted = true;

    // Bind chrome listeners.
    this.onToggleClick  = (): void => this.handleToggleLayout();
    // The global entry point Rick asked for. It goes through `store.open` — the SAME door
    // a doc-link click uses — so the button and the links cannot drift into two behaviours,
    // which is the drift this row was filed about.
    this.onRootsClick   = (): void => { this.store.open("doc", DOC_ROOTS_HREF, "Files"); };
    this.onCloseClick   = (): void => this.handleCloseClick();
    this.onBackClick    = (): void => { this.store.back(); };
    this.onBustClick    = (): void => this.handleBustOut();
    this.onSplitterDown = (ev: MouseEvent): void => this.handleSplitterDown(ev);
    this.onDocClick     = (ev: MouseEvent): void => this.handleDocumentClick(ev);

    this.toggleBtn.addEventListener("click", this.onToggleClick);
    this.rootsBtn.addEventListener("click", this.onRootsClick);
    this.closeBtn.addEventListener("click", this.onCloseClick);
    this.backBtn.addEventListener("click", this.onBackClick);
    this.bustBtn.addEventListener("click", this.onBustClick);
    this.splitter.addEventListener("mousedown", this.onSplitterDown);
    this.unbindCardSplitter = initCardSplitter(this.pane);
    document.addEventListener("click", this.onDocClick);
    this.unbindPodcast = bindPodcastLinks();
    if (this.taskReader !== null) this.stopApproveWatch = observeApproveLinks(document.body, this.taskReader);

    this.updateToggleTooltip();

    // Store-change reactions.
    this.unsubscribers.push(
      this.bus.on<StoreReadingPaneChangedPayload>(
        "store_reading_pane_changed",
        (e) => this.applyState(e.payload.changeKind),
      ),
    );
    this.unsubscribers.push(
      this.bus.on<StoreActionRequiredChangedPayload>(
        "store_action_required_changed",
        () => this.reconcileActionRequired(),
      ),
    );

    // Initial paint — honors persisted layout mode + any pre-mount AR state.
    this.reconcileActionRequired();
    this.applyState();
  }

  /**
   * Removes every listener and subscription the renderer added and clears its root.
   */
  unmount(): void {
    for (const off of this.unsubscribers) off();
    this.unsubscribers.length = 0;

    this.toggleBtn.removeEventListener("click", this.onToggleClick);
    this.rootsBtn.removeEventListener("click", this.onRootsClick);
    this.closeBtn.removeEventListener("click", this.onCloseClick);
    this.backBtn.removeEventListener("click", this.onBackClick);
    this.bustBtn.removeEventListener("click", this.onBustClick);
    this.splitter.removeEventListener("mousedown", this.onSplitterDown);
    document.removeEventListener("click", this.onDocClick);
    this.unbindPodcast?.();
    this.unbindPodcast = null;
    this.stopApproveWatch?.();
    this.stopApproveWatch = null;
    this.detachDragListeners();
    this.unbindCardSplitter?.();
    this.unbindCardSplitter = null;

    // Surrender any lifted AR widget back home so unmount leaves the DOM clean.
    this.moveArHome();

    this.root    = null;
    this.mounted = false;
  }

  /**
   * Repaints the pane from the store immediately; used by tests.
   */
  forceRenderForTesting(): void {
    this.applyState();
  }

  // -------------------------------------------------------------------------
  // Central paint — reads store state, mutates the pane DOM. Idempotent.
  // -------------------------------------------------------------------------

  private applyState( changeKind: ReadingPaneChangeKind | null = null ): void {
    /* c8 ignore next */ // defensive: subscriptions are detached in unmount() before mounted flips false.
    if (!this.mounted) return;

    const mode = this.store.getLayoutMode();
    document.body.setAttribute("data-layout-mode", mode);

    const willOpen  = this.store.isPaneOpen();
    const wasOpen   = this.shell.classList.contains("pane-open");
    // Capture the center scroll anchor BEFORE the pane-open boundary flips
    // (only that transition hands off the scroll container — legacy `:11088`).
    const anchor: ScrollAnchor | null =
      (mode === "horizontal" && willOpen !== wasOpen) ? this.captureCenterScrollAnchor() : null;

    // WP5 — the AR widget outranks the console: the response card is blocking. Row 0c23fb54:
    // it no longer replaces the body. It sits in its own slot above, and the abstract or
    // document stays visible below it.
    const arInPane    = this.store.isActionRequiredInPane();
    const showConsole = !arInPane && this.store.getPaneContent() === "console";
    if (arInPane) this.moveArIntoPane();
    else          this.moveArHome();
    // While the console shows, the reading body is hidden but NOT repainted — and leaving
    // the console does not repaint it either, since the stack did not move. So closing the
    // console returns the document exactly as it was, with no iframe reload. The card
    // arriving or leaving does not move the stack either, so it does not repaint the body.
    if (!showConsole && !UNCHANGED_ENTRY_KINDS.has(changeKind)) this.renderEntry(this.store.currentEntry());
    const entry = this.store.currentEntry();
    this.body.hidden = showConsole || (arInPane && entry === null);
    if (this.consoleMount !== null) this.consoleMount.hidden = !showConsole;

    this.pane.hidden = !willOpen;
    this.shell.classList.toggle("pane-open", willOpen);
    // showConsole is false while the card is in the pane, so the card's title always wins.
    this.titleEl.textContent = showConsole
      ? (this.store.consoleTitle() as string)
      : paneTitle(arInPane, entry?.title);
    this.backBtn.disabled = !this.store.canGoBack();
    // Bust-out POPS the console out to its own page (Rick's ruling 2026-09-28) — which needs a
    // seat to name, so a pane built without the seat reader keeps it disabled. The seat is read
    // at click time, not here: the pane changes to "console" BEFORE the store starts watching.
    this.bustBtn.disabled = showConsole && this.consoleSeat === null;

    this.applyPaneSplitRatio();

    if (anchor !== null) this.restoreCenterScrollAnchor(anchor);
  }

  // -------------------------------------------------------------------------
  // Entry rendering (abstract markdown / doc iframe)
  // -------------------------------------------------------------------------

  private renderEntry( entry: ContentPaneEntry | null ): void {
    if (entry === null) {
      this.body.replaceChildren();
      return;
    }
    if (entry.type === "abstract") {
      const frag = html`${renderMarkdown(entry.payload)}`;
      this.body.replaceChildren(frag);
      // Strip any absolute-loopback anchor prefixes so they resolve remotely
      // (the document-level interceptor only catches /app/docs?path= forms).
      const anchors = this.body.querySelectorAll("a[href]");
      for (const a of Array.from(anchors)) {
        const raw  = a.getAttribute("href");
        const norm = this.normalizeDocLinkHref(raw);
        if (norm !== null && norm !== raw) a.setAttribute("href", norm);
      }
      return;
    }
    // entry.type === "doc"
    const frame = document.createElement("iframe");
    const src   = this.normalizeDocLinkHref(entry.payload);
    /* c8 ignore next */ // defensive: doc payloads are always non-empty hrefs from open(); the null arm guards a malformed push.
    frame.setAttribute("src", src ?? entry.payload);
    frame.setAttribute("title", entry.title || "Document");
    this.bindIframeLinkInterception(frame);
    this.body.replaceChildren(frame);
  }

  // -------------------------------------------------------------------------
  // WP5 — action-required lift / restore
  // -------------------------------------------------------------------------

  // Count prompts still demanding a response (non-terminal). The store keeps
  // responded/expired/cancelled items in `list()`, so we must filter by state —
  // a raw length would lift the pane and never drain it.
  private activeActionRequiredCount(): number {
    return countLiveActionRequired(this.actionRequired.list());
  }

  private reconcileActionRequired(): void {
    if (this.store.getLayoutMode() !== "horizontal") return;
    const count = this.activeActionRequiredCount();
    if (count > 0 && !this.store.isActionRequiredInPane()) {
      this.store.enterActionRequiredPane();
    } else if (count === 0 && this.store.isActionRequiredInPane()) {
      this.store.exitActionRequiredPane();
    }
  }

  private moveArIntoPane(): void {
    if (this.arSection !== null) return;   // already lifted
    const section = document.getElementById("action-required-section");
    if (section === null) return;
    this.arSection    = section;
    this.arHomeParent = section.parentNode;
    this.arHomeNext   = section.nextSibling;
    section.classList.add("in-reading-pane");
    this.arSlot.replaceChildren(section);
    this.arSlot.hidden = false;
  }

  private moveArHome(): void {
    if (this.arSection === null) return;   // nothing lifted
    const section = this.arSection;
    section.classList.remove("in-reading-pane");
    // arHomeParent is non-null: moveArIntoPane only lifts a section it found in
    // the DOM (so it had a parent). The cast encodes that invariant — no
    // defensive branch, per the no-silent-fallback mandate.
    (this.arHomeParent as Node).insertBefore(section, this.arHomeNext);
    this.arSlot.hidden = true;
    this.arSection    = null;
    this.arHomeParent = null;
    this.arHomeNext   = null;
  }

  // -------------------------------------------------------------------------
  // Chrome handlers
  // -------------------------------------------------------------------------

  private handleToggleLayout(): void {
    const mode = this.store.toggleLayoutMode();
    // Switching TO horizontal with AR active → lift it (the store's toggle does
    // not know the AR count; that coordination is the renderer's, as in legacy).
    if (mode === "horizontal" && this.activeActionRequiredCount() > 0) {
      this.store.enterActionRequiredPane();
    }
    this.updateToggleTooltip();
  }

  private handleCloseClick(): void {
    // With the card in the pane, close clears only the content below it: the store keeps
    // the pane open while the card is there (row 0c23fb54). The console is hidden under the
    // card, not below it, so close leaves it alone until the card goes.
    if (this.store.isActionRequiredInPane() && this.store.getPaneContent() === "console") return;
    // Closing the console returns to the reading stack, untouched (plan §4's "close" exit).
    if (this.store.getPaneContent() === "console") {
      this.store.showReading();
      return;
    }
    this.store.close();
  }

  private handleBustOut(): void {
    if (this.store.getPaneContent() === "console") {
      this.popOutConsole();
      return;
    }
    const entry = this.store.currentEntry();
    if (entry === null) return;

    let win: WindowDocLike | null;
    if (entry.type === "doc") {
      const src = this.normalizeDocLinkHref(entry.payload);
      /* c8 ignore next */ // defensive: doc payloads are non-empty; the null arm guards a malformed entry.
      win = this.win.open(src ?? entry.payload, "_blank");
    } else {
      win = this.win.open("", "_blank");
      if (win !== null) {
        const safeTitle = (entry.title || "Abstract").replace(
          /[&<>"]/g,
          (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;" }[c] as string),
        );
        // Body is sanitized by renderMarkdown's DOMPurify pass; title is escaped above.
        const bodyHtml = this.renderMarkdownToString(entry.payload);
        win.document.open();
        win.document.write(
          "<!DOCTYPE html><html><head><meta charset=\"utf-8\">" +
          "<title>" + safeTitle + "</title>" +
          "<link rel=\"stylesheet\" href=\"/static/css/lupin-base.css\">" +
          "<style>" + BUSTOUT_BASE_CSS + "</style>" +
          "</head><body>" + bodyHtml + "</body></html>",
        );
        win.document.close();
      }
    }
    // Only collapse the pane if the tab actually opened.
    if (win !== null) this.store.close();
  }

  // Row 27760534 — the console's bust-out. It opens the console's OWN page rather than a
  // mirrored blank window: that page stands alone (reload, bookmark), and the legacy client
  // will open the very same URL. Then the pane leaves the console exactly as its close button
  // does, which unwatches here — so the seat is watched by one tab, the new one, not two.
  private popOutConsole(): void {
    // Only reachable with a reader: applyState keeps the button disabled without one.
    const seat = ( this.consoleSeat as () => string | null )();
    if (seat === null) return;
    const title = this.store.consoleTitle() as string;
    if (this.win.open(buildConsolePageHref(seat, title), "_blank") !== null) this.store.showReading();
  }

  // Render markdown to an HTML string for bust-out (renderMarkdown returns a
  // RawValue carrying the sanitized HTML).
  private renderMarkdownToString( text: string ): string {
    const value = renderMarkdown(text) as { __raw: string };
    return value.__raw;
  }

  private updateToggleTooltip(): void {
    this.toggleBtn.title = this.store.getLayoutMode() === "horizontal"
      ? "Switch back to vertical layout"
      : "Switch to horizontal layout (Reading Pane on right). Best at viewports ≥ 1200px wide.";
  }

  // -------------------------------------------------------------------------
  // Document-level click delegation — abstract indicators + doc-links
  // -------------------------------------------------------------------------

  private handleDocumentClick( ev: MouseEvent ): void {
    const target = ev.target as Element | null;
    /* c8 ignore next */ // defensive: a fired click always has a non-null Element target in DOM + happy-dom.
    if (target === null) return;

    // 🔴 DOC LINKS ARE HANDLED FIRST AND IN *EVERY* LAYOUT MODE (row 47759aa3).
    // This used to sit below a blanket `getLayoutMode() !== "horizontal"` return,
    // so in vertical layout the click was never claimed and the anchor's
    // `target="_blank"` opened a new tab. Measured on :7999 2026-09-26:
    // horizontal intercepted and rendered in the pane, vertical did not.
    // Rick's ruling 2026-09-26: a history doc link renders in the content area
    // wherever the layout puts it — on top of the accordion, or to the right.
    // Row a3975cf4 — an approve link is claimed ahead of the doc-link branch: on a pane-resident
    // surface (the action-required card) the doc-link branch opens a new tab for what it claims,
    // and an approve link must never navigate anywhere.
    if (this.approveSender !== null && handleApproveLinkClick(ev, target, this.approveSender)) return;
    if (this.approveSender !== null && handleApprovePriorityLinkClick(ev, target, this.approveSender)) return;
    if (this.approveSender !== null && handleBatchApproveLinkClick(ev, target, this.approveSender)) return;
    if (this.taskReader !== null && handleViewLinkClick(ev, target, this.taskReader, (a, text, title) => this.showAbstractFor(a, text, title))) return;
    if (this.taskReader !== null && handleBatchViewLinkClick(ev, target, this.taskReader, (a, text, title) => this.showAbstractFor(a, text, title))) return;

    if (this.routeDocLinkClick(ev, target)) return;

    // Everything below remains horizontal-only. The ruling was about doc links;
    // widening the abstract-indicator behaviour would be a change nobody asked
    // for, so the gate stays exactly where it was for that branch.
    if (this.store.getLayoutMode() !== "horizontal") return;

    const indicator = target.closest(".abstract-indicator");
    if (indicator !== null) {
      ev.stopPropagation();
      // Read data-abstract RAW — the mux writer stores it raw via setAttribute
      // (no encode), so the reader must be raw too (within-mux write/read
      // symmetry). A prior decodeURIComponent here threw URIError on any bare
      // `%` in prose (e.g. "100% done") → ~10% of clicks failed silently.
      // Do NOT "match legacy": legacy ENCODES both sides (notifications.js
      // write :7230+ / read :10022); matching it would mean ADDING
      // encodeURIComponent to BOTH mux writer + reader — the opposite of this
      // fix. The raw/raw symmetry is the intended end-state.
      const abstract = indicator.getAttribute("data-abstract") ?? "";
      this.openAbstractInPane(abstract, this.deriveIndicatorTitle(indicator));
      return;
    }

  }

  /**
   * Open an abstract in the pane, or close it when already showing.
   *
   * A second click on the identical abstract toggles the pane closed (97bfb8c).
   * Returns what the store's open returns. The store always accepts now,
   * so an abstract opens below a live action-required card.
   */
  private openAbstractInPane( abstract: string, title: string ): boolean {
    if (this.store.isAbstractShown(abstract)) {
      this.store.close();
      return true;
    }
    return this.store.open("abstract", abstract, title);
  }

  /**
   * Show text the way an abstract 📋 click does.
   *
   * Horizontal layout uses the pane and any other layout uses the tooltip beside `anchor`.
   * Content inside the card, while the card is in the pane, keeps using the tooltip.
   * The 📄 ticket link calls this, so it cannot open anything else.
   */
  private showAbstractFor( anchor: Element, abstract: string, title: string ): void {
    const ownCard = this.store.isActionRequiredInPane() && isPaneResidentAnchor(anchor);
    if (this.store.getLayoutMode() === "horizontal" && !ownCard && this.openAbstractInPane(abstract, title)) return;
    if (this.tooltip !== null) this.tooltip.showFor(anchor, abstract);
  }

  /**
   * The ONE in-app open path for a doc link. Returns true when this click was
   * a doc link and has been dealt with, so the caller stops.
   *
   * Requires:
   *   - `target` is the clicked element
   *
   * Ensures:
   *   - a doc link on a pane-resident surface opens a NEW TAB explicitly and is
   *     reported as handled
   *   - any other doc link is opened IN THE PANE, in every layout mode
   *   - a non-doc-link click is left completely untouched and reports false
   */
  private routeDocLinkClick( ev: MouseEvent, target: Element ): boolean {
    const anchor = target.closest("a[href]");
    if (anchor === null) return false;
    const normalized = normalizeDocLinkHref(anchor.getAttribute("href"));
    if (!isDocLinkHref(normalized)) return false;

    // The pane is SHARED with the live action-required response buttons, and
    // opening a doc calls replaceChildren — which would delete the buttons the
    // user is mid-way through pressing. Legacy paid for this twice (11c01fbc,
    // 17ce50a5). These links open a new tab, and now they do it EXPLICITLY:
    // markdown.ts no longer stamps `_blank` on a doc link, so relying on the
    // attribute would leave them navigating the current tab instead.
    if (isPaneResidentAnchor(anchor)) {
      ev.preventDefault();
      this.win.open(normalized as string, "_blank", "noopener,noreferrer");
      return true;
    }

    ev.preventDefault();
    this.store.open("doc", normalized as string, anchor.textContent || "Doc");
    return true;
  }

  private deriveIndicatorTitle( indicator: Element ): string {
    const card    = indicator.closest(".sender-card, .notification-message, .conversation-pair");
    const titleEl = card !== null ? card.querySelector(".message-text") : null;
    if (titleEl === null) return "Notification details";
    /* c8 ignore next */ // Element.textContent is never null at runtime; the ?? "" guards the DOM type only.
    const text = titleEl.textContent ?? "";
    return text.trim().slice(0, TITLE_MAX);
  }

  // -------------------------------------------------------------------------
  // Iframe link interception (parent-owned, same-origin)
  // -------------------------------------------------------------------------

  private bindIframeLinkInterception( frame: HTMLIFrameElement ): void {
    frame.addEventListener("load", () => this.handleIframeLoad(frame));
  }

  /* c8 ignore start */ // iframe.contentDocument is unavailable in happy-dom; the load-time wiring shell is exercised only in a real browser (E2E smoke). The inner click logic is unit-tested directly via handleIframeLinkClick().
  private handleIframeLoad( frame: HTMLIFrameElement ): void {
    let idoc: Document | null;
    try { idoc = frame.contentDocument; } catch (_e) { idoc = null; }
    if (idoc === null) return;
    idoc.addEventListener("click", (ev) => this.handleIframeLinkClick(ev as MouseEvent));
  }
  /* c8 ignore stop */

  // Pure-ish iframe click handler — extracted so it is unit-testable without a
  // live same-origin iframe document (which happy-dom cannot provide).
  private handleIframeLinkClick( ev: MouseEvent ): void {
    const target = ev.target as Element | null;
    const a = target !== null ? target.closest("a[href]") : null;
    if (a === null) return;
    // The folder listing's ↗ link opens its own tab through its target="_blank"; claiming it would render it in the pane.
    if (isNewTabAnchor(a)) return;
    const norm = this.normalizeDocLinkHref(a.getAttribute("href"));
    if (norm === null) return;
    if (norm.startsWith(DOC_LINK_PREFIX)) {
      ev.preventDefault();
      this.store.open("doc", norm, a.textContent || "Doc");
    } else if (/^https?:\/\//.test(norm)) {
      ev.preventDefault();
      this.win.open(norm, "_blank", "noopener,noreferrer");
    }
    // else: same-origin non-doc relative link — let the iframe navigate.
  }

  // -------------------------------------------------------------------------
  // Split ratio + toolbar centering
  // -------------------------------------------------------------------------

  private applyPaneSplitRatio(): void {
    this.applyRatioToDom(this.store.getSplitRatio());
  }

  // Apply a ratio to the flex geometry + toolbar var WITHOUT touching the store
  // (used live during a drag; the store commit happens on mouseup).
  private applyRatioToDom( ratio: number ): void {
    this.leftColumn.style.flexGrow  = (ratio * 100).toFixed(2);
    this.leftColumn.style.flexBasis = "0";
    this.pane.style.flexGrow        = ((1 - ratio) * 100).toFixed(2);
    this.pane.style.flexBasis       = "0";
    this.updateToolbarPosition(ratio);
  }

  private updateToolbarPosition( ratio: number ): void {
    const docEl = document.documentElement;
    if (this.store.getLayoutMode() !== "horizontal") {
      docEl.style.removeProperty("--toolbar-center-x");
      return;
    }
    const paneOpen  = this.shell.classList.contains("pane-open");
    const centerPct = paneOpen ? (ratio / 2) * 100 : 50;
    docEl.style.setProperty("--toolbar-center-x", `${centerPct.toFixed(2)}%`);
  }

  // -------------------------------------------------------------------------
  // Splitter drag
  // -------------------------------------------------------------------------

  private handleSplitterDown( ev: MouseEvent ): void {
    ev.preventDefault();
    this.dragging = true;
    this.splitter.classList.add("dragging");
    document.body.classList.add("splitter-dragging");
    this.onDragMove = (e: MouseEvent): void => this.handleDragMove(e);
    this.onDragUp   = (): void => this.handleDragUp();
    document.addEventListener("mousemove", this.onDragMove);
    document.addEventListener("mouseup", this.onDragUp);
  }

  private handleDragMove( ev: MouseEvent ): void {
    /* c8 ignore next */ // defensive: drag listeners are detached on mouseup, so a move with dragging=false can't fire in practice.
    if (!this.dragging) return;
    const rect = this.shell.getBoundingClientRect();
    if (rect.width <= 0) return;
    let ratio = (ev.clientX - rect.left) / rect.width;
    if (ratio < 0.30) ratio = 0.30;
    if (ratio > 0.85) ratio = 0.85;
    // Live DOM apply only — store commit deferred to drag-end (avoid churn).
    this.applyRatioToDom(ratio);
    this.lastDragRatio = ratio;
  }
  private lastDragRatio: number | null = null;

  private handleDragUp(): void {
    /* c8 ignore next */ // defensive: the mouseup listener is attached only during an active drag and detached here, so a !dragging call can't fire in practice.
    if (!this.dragging) return;
    this.dragging = false;
    this.splitter.classList.remove("dragging");
    document.body.classList.remove("splitter-dragging");
    if (this.lastDragRatio !== null) {
      this.store.setSplitRatio(this.lastDragRatio);
      this.lastDragRatio = null;
    }
    this.detachDragListeners();
  }

  private detachDragListeners(): void {
    if (this.onDragMove !== null) {
      document.removeEventListener("mousemove", this.onDragMove);
      this.onDragMove = null;
    }
    if (this.onDragUp !== null) {
      document.removeEventListener("mouseup", this.onDragUp);
      this.onDragUp = null;
    }
  }

  // -------------------------------------------------------------------------
  // Scroll-position preservation across the pane-open scroll-container handoff
  // -------------------------------------------------------------------------

  private captureCenterScrollAnchor(): ScrollAnchor | null {
    const container = this.leftColumn.querySelector(".container");
    if (container === null) return null;
    const cards = container.querySelectorAll(
      ".conversation-pair, .notification-message, .sender-card",
    );
    for (const el of Array.from(cards)) {
      const top = el.getBoundingClientRect().top;
      if (top >= NAV_OFFSET_PX) return { el, top };
    }
    return null;
  }

  private restoreCenterScrollAnchor( anchor: ScrollAnchor ): void {
    /* c8 ignore next */ // defensive: capture + restore run in the same synchronous applyState() pass, so the anchored card is always still connected at restore time.
    if (!anchor.el.isConnected) return;
    const delta    = anchor.el.getBoundingClientRect().top - anchor.top;
    scrollByDelta(this.shell.classList.contains("pane-open"), this.leftColumn, globalThis as unknown as { scrollY: number; scrollBy( x: number, y: number ): void }, delta);
  }

  // -------------------------------------------------------------------------
  // href normalization
  // -------------------------------------------------------------------------

  // Delegates to the shared predicate module so this renderer and the markdown
  // emitter cannot disagree about what a doc link is (row 47759aa3).
  private normalizeDocLinkHref( href: string | null ): string | null {
    return normalizeDocLinkHref(href);
  }
}

/**
 * Returns the descendant of root matching the selector, and throws if there is none.
 *
 * Used at mount time so every pane element is known to exist.
 */
function req<T extends HTMLElement>( root: HTMLElement, selector: string ): T {
  const el = root.querySelector<T>(selector);
  if (el === null) throw new Error(`ReadingPaneRenderer.mount: ${selector} not found`);
  return el;
}
/**
 * Returns the element with the given ID, and throws if the page has none.
 */
function reqId<T extends HTMLElement = HTMLElement>( id: string ): T {
  const el = document.getElementById(id) as T | null;
  if (el === null) throw new Error(`ReadingPaneRenderer.mount: #${id} not found`);
  return el;
}

/**
 * Factory — production code constructs via `createReadingPaneRenderer`.
 * Matches the Phase 5/6 renderer factory pattern.
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line.
export function createReadingPaneRenderer(
  opts: ReadingPaneRendererOptions,
): ReadingPaneRenderer {
  return new ReadingPaneRendererImpl(opts);
}
