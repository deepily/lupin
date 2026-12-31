/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.
// Multiplexer Phase 4 — NotificationStore.
//
// Plain reducer (no XState per Q6 — append-mostly list with expiry sweep).
// Consumes:
//   - notification_queue_update : new-notification arrival (when payload.notification present)
//                                 OR queue resync (when only payload.unplayed_count present)
//   - notification_responded    : mark responded=true on matching id_hash
//   - notification_expired      : move from active to history (idempotent)
//   - sys_time_update           : local expiry sweep — any active item with
//                                 expires_at < now moves to history with
//                                 source: "local-sweep"
// Emits:
//   - store_notifications_changed { changeKind, id_hash?, source? }
// Persists:
//   - lupin:notifications:unread-count envelope (schemaVersion=2)
//     payload shape: {ids: string[], lastSeenTs: number}; the count is ids.length, 500 at most
//     250ms tail debounce on writes (per Pass 1 F5).
//
// Spec drift recorded in execution log § "Spec drifts re-audited at execute
// time": design says subscribe to `notification_received` but server-canonical
// event is `notification_queue_update` with payload `{notification: {...}}`.
// Field normalization: server `timestamp` (ISO string) → client `ts` (ms
// epoch); server `response_requested` → client `action_required`.
//
// Per P1 Option C ratification 2026-05-04 PM: server replay on auth_success
// is NOT implemented; active list starts empty on construct + populates from
// live events from auth_success onward. Reload loses in-flight active list.
// Promotion to server replay or full-list persistence tracked in TODO.md
// § "✅ Q2 OPTION C RATIFIED — P1 server-replay deferred".

import type { EventBus } from "../shared/EventBus";
import type { StorageService } from "../shared/StorageService";
import type {
  LupinEvent,
  Notification,
  NotificationChangeKind,
  NotificationFilterMode,
  PredictionHint,
  OperatorMessageSentPayload,
  SessionTopicPayload,
  BroadcastAckPayload,
  StoreNotificationsChangedPayload,
  StoreNotificationTtsIntentPayload,
  StorePodcastAutoplayIntentPayload,
  VoicePersona,
} from "../shared/types";
// VALUE import, not type-only: the ONE TypeScript spelling of the ack type, pinned
// against the server's by test_broadcast_ack_type_spellings_agree.py. Never inline it.
import { COMMONS_BROADCAST_ACK_TYPE } from "../shared/types";
import { parseResponseQuestions } from "./responseQuestions";
import { formatReplyText } from "../../shared/reply-format.js";
import { firstPlayHereLink, playHereTitle } from "../shared/podcastAutoplayLink";
// Cold-load hydration (2026-06-11): type-only import of the ONE canonical
// senders-visible row shape (SessionStripStore owns the definition — WP9
// introduced it; SenderStore + this store consume the SAME records from the
// single boot fetch). No runtime coupling.
import type { ServerSenderHydrationRecord } from "./SessionStripStore";
// P0 5ebd2aff, Rick's ruling 1 — the history-window picker model (legacy parity).
import {
  HISTORY_WINDOW_KEY,
  parseStoredHistoryWindow,
  serializeHistoryWindow,
  type HistoryWindow,
} from "./historyWindow";

// Persisted envelope shape (StorageService prepends `lupin:` prefix; key is
// `notifications:unread-count`).
interface UnreadCountEnvelope {
  ids         : string[];
  lastSeenTs  : number;
}

const STORAGE_KEY            = "notifications:unread-count";
const STORAGE_SCHEMA_VERSION = 2;   // 1 held a bare count, which no row could lower
const PERSIST_DEBOUNCE_MS    = 250;
// A row outside the reloaded history window can never be removed, so the oldest ids are dropped past this.
const MAX_UNREAD_IDS         = 500;

// Row 98305d96 (Rick 2026-09-10 ~15:57, "port legacy user filter"): the Mine switch is
// legacy's ADMIN filter over whose JOBS a notification came from, and the SERVER applies
// it. "others" asks senders-visible for exclude_own_jobs (coldHistoryHydration); "own" and
// "all" send the same request, exactly as legacy does, because every notification has one
// recipient and "all users" cannot widen it. The mode is stored under legacy's raw
// localStorage key, shared with it like the history window.
// It REPLACES the 2026-06-29 message-DIRECTION predicate, which hid every reply bubble
// under the default "own" (parity doc C2, second cause). Nothing filters in the browser.
/** The storage key of the Mine switch, shared with the legacy client. */
export const FILTER_MODE_KEY = "notifications_filter_preference";
const DEFAULT_FILTER_MODE: NotificationFilterMode = "own";

// ---------------------------------------------------------------------------
// Cold-load history hydration (2026-06-11) — supporting types + window helper.
// Design: src/rnd/v0.1.8/2026.06.11-mux-cold-load-notification-hydration-design.md
// ---------------------------------------------------------------------------

/** The slice of the API client the store needs: a `get` that returns the parsed body. */
export interface NotificationHistoryApiClient {
  get<T>(path: string): Promise<T>;
}

/** The inputs of a history load: the user's email, the hours to look back and the senders. */
export interface HydrateHistoryOptions {
  userEmail      : string;
  // Hours to look back (historyWindow.effectiveHoursForQuery). null = "All
  // time": no cutoff and no `hours` param, exactly as legacy sends it.
  effectiveHours : number | null;
  // The boot-time senders-visible snapshot — the SAME records the strip and
  // SenderStore hydrate from (single fetch, three consumers).
  senders        : ReadonlyArray<ServerSenderHydrationRecord>;
}

// One row from GET /api/notifications/conversation-by-date/{sender}/{email}
// (notifications.py get_sender_conversation_by_date serialization). DB-null
// optionals arrive as null, not undefined — the normalizer copies only
// string values through.
interface ServerHistoryRow {
  id                ?: string;          // DB row UUID — the cross-surface identity key
  sender_id         ?: string;
  message           ?: string;
  title             ?: string | null;
  abstract          ?: string | null;
  timestamp         ?: string;          // ISO, app-timezone
  time_display      ?: string | null;
  progress_group_id ?: string | null;
  operator_sent     ?: boolean;         // the user's own message to this card's session
  not_delivered     ?: boolean;         // set with operator_sent when nobody received it
  [k: string]       : unknown;
}

// The history window's virgin default (48 h, legacy `parseInt( storedWindow ) || 48`)
// now lives in historyWindow.ts with the picker model. The 2026-06-11 ruling
// made it a SILENT default with no selector; Rick's 2026-09-10 ruling 1
// (P0 5ebd2aff) restores the legacy selector and its shared localStorage key.
// Re-exported so existing importers keep working.
export { DEFAULT_HISTORY_WINDOW_HOURS } from "./historyWindow";

/** The cold-load lifecycle of the history: idle, loading, done or failed. */
export type HistoryHydrationState = "idle" | "loading" | "done" | "failed";

/**
 * Turns a rejection reason into a readable string.
 *
 * An Error gives its message; anything else is converted with String.
 */
function describeRejection(reason: unknown): string {
  return reason instanceof Error ? reason.message : String(reason);
}

// ---------------------------------------------------------------------------
// Public interface
// ---------------------------------------------------------------------------

/** The notifications the page shows: the active list, the history and the unread count. */
export interface NotificationStore {
  /** Active notifications (not expired, not in history). */
  list(): ReadonlyArray<Notification>;
  /** Expired or otherwise archived notifications. */
  history(): ReadonlyArray<Notification>;
  /** Count of notifications not yet acknowledged by the user. */
  unreadCount(): number;
  /** Mark a specific notification as read (decrements unread_count). */
  markRead(idHash: string): void;
  /** Mark every active notification as read in one shot (e.g. inbox open). */
  markAllRead(): void;
  /**
   * The render source for the sender section. Since row 98305d96 the filter runs on the
   * SERVER (the history request), so this is every active notification, reply bubbles
   * included — the same rows as `list()`. Both names stay because renderers read both.
   */
  visibleEntries(): ReadonlyArray<Notification>;
  /** Row 98305d96 — the admin Mine switch: "own" (👤 Mine), "others" (🚫 Not Mine), "all" (👥 All Users). */
  filterMode(): NotificationFilterMode;
  /**
   * Row 98305d96 — set the mode, store it under legacy's raw key (FILTER_MODE_KEY),
   * and emit `store_notifications_changed { changeKind: "filtered" }`.
   * coldHistoryHydration reloads on that event, as legacy's setFilterMode reloads.
   *
   * 🔴 B-3 F3 — REFUSES FOR A NON-ADMIN, AND THE REFUSAL IS HERE RATHER THAN IN THE UI.
   * The pane is admin-only and hidden by default, but a hidden control is not an absent
   * one: the store is reachable from the test hook, from a stale persisted mode, and
   * from any future caller that forgets. A refusal at the SETTER cannot be routed
   * around by anything that fails to ask first.
   *
   * Refusing means refusing ENTIRELY — no state change, no persist, no emit. A persist
   * alone would be the worst outcome available: the refusal would hold for this page
   * and evaporate on the next reload, when the mode is read back from storage.
   *
   * @returns true when the mode was applied, false when it was refused.
   */
  setFilterMode( mode: NotificationFilterMode ): boolean;
  /** Row 98305d96 — true only for "others", the one mode that narrows what the server returns (drives empty-state copy). */
  isFilterActive(): boolean;
  /**
   * B3 (01-C) — remove the given notifications from the active list (the
   * clear-all primitive). The header renderer deletes each id server-side
   * (DELETE /api/notifications/{id_hash}) over `visibleEntries()` THEN calls
   * this with the SUCCESSFULLY-deleted ids only (partial-failure safe — failed
   * ids stay in the store). Emits one `store_notifications_changed { "removed" }`.
   * Unknown ids are skipped. (Realizes F-Krishna-BC3's clearAll() as the
   * filter-scoped, partial-failure-correct removal Rick's ruling requires.)
   */
  removeByIdHashes( idHashes: ReadonlyArray<string> ): void;
  /**
   * Cold-load history hydration (2026-06-11) — fetch each in-window sender's
   * conversation-by-date history and bulk-seed the active list, then emit a
   * single `store_notifications_changed { changeKind: "hydrated" }`.
   *
   * Contract (per the design note §2/§4):
   *   - senders outside the window (last_activity older than effectiveHours,
   *     or missing/unparseable) are skipped
   *   - per-sender fetch failures are skipped (best-effort; never rejects)
   *   - rows whose id already exists in the store are skipped (live-first
   *     wins; the reverse order — hydrate-first, live re-arrival — is handled
   *     by onQueueUpdate's existing idempotent-re-arrival branch)
   *   - seeded rows NEVER bump unread, NEVER set expires_at, and force
   *     action_required=false (historical rows are conversation history,
   *     never live prompts)
   *   - idempotent: a second call is a no-op (isHistoryHydrated guard)
   */
  hydrateHistory(api: NotificationHistoryApiClient, opts: HydrateHistoryOptions): Promise<void>;
  isHistoryHydrated(): boolean;
  /**
   * Cold-load hydration STATE (2026-09-10, P0 5ebd2aff). Lets the list pane say
   * "loading" or "could not load" instead of painting a pending or failed
   * hydration as an empty inbox — measured: senders-visible took 52.8 s for
   * Rick against a 10 s client timeout, and the pane said "No notifications yet."
   * Lifecycle: idle → loading → done | failed; failed → loading on retry.
   */
  historyHydrationState(): HistoryHydrationState;
  /** The failure reason while the state is "failed"; null otherwise. */
  historyHydrationError(): string | null;
  /** Mark the cold-load hydration in flight. Emits `store_notifications_changed { "hydration_state" }`. */
  markHistoryHydrationLoading(): void;
  /** Mark the cold-load hydration failed with a human-readable reason. Emits `{ "hydration_state" }`. */
  markHistoryHydrationFailed(reason: string): void;
  /**
   * The history window the picker shows (P0 5ebd2aff, Rick's ruling 1). Read
   * from the legacy client's raw key at construction, so both clients agree.
   */
  historyWindow(): HistoryWindow;
  /**
   * Set the history window (legacy setHistoryWindow).
   *
   * Ensures:
   *   - the same value as now → no write, no emit (legacy skips the reload)
   *   - otherwise the legacy raw key holds the serialized value and one
   *     `store_notifications_changed { "history_window" }` is emitted —
   *     coldHistoryHydration reloads on it
   */
  setHistoryWindow(w: HistoryWindow): void;
  /**
   * Drop the loaded history so hydrateHistory can run again (legacy
   * clearSenderGroups before a window-change reload).
   *
   * Ensures:
   *   - the active list is empty, history is un-hydrated, the state is idle
   *   - archived notifications and unread accounting are untouched (hydration
   *     never counted unread either)
   *   - one `store_notifications_changed { "history_reset" }` is emitted
   */
  resetHistoryHydration(): void;
  /** Test/cleanup helper: flush any pending persistence write immediately. */
  flushPersistenceForTesting(): void;
  /** Test/cleanup helper: cancel any pending persistence timer. */
  disposeForTesting(): void;
}

/** Options for `createNotificationStore`: bus, storage, test hooks and the admin flag. */
export interface NotificationStoreOptions {
  bus     : EventBus;
  storage : StorageService;
  // Test injection — production uses globalThis.setTimeout.
  setTimeoutFn?    : (cb: () => void, ms: number) => unknown;
  clearTimeoutFn?  : (id: unknown) => void;
  // Test injection — production uses Date.now.
  nowFn?           : () => number;
  // P0 5ebd2aff, ruling 1 — raw storage shared with the legacy client for the
  // history window. Defaults to globalThis.localStorage; tests inject a fake or null.
  sharedStorage?   : Pick<Storage, "getItem" | "setItem"> | null;
  /**
   * B-3 F3 — is the signed-in user an admin? REQUIRED, and deliberately given NO
   * DEFAULT: a default here would have to be one of two wrong things. `true` opens an
   * admin-only control to everyone the day a caller forgets to pass it; `false`
   * silently disables the switch for the admin it was built for, which presents as
   * "the buttons do nothing" and is the harder one to diagnose. A required field makes
   * the compiler ask the question instead.
   *
   * A FUNCTION, not a boolean: admin-ness is resolved from the auth payload, which
   * arrives after the stores are constructed.
   */
  isAdmin : () => boolean;
  /** Unsent text an expiry submits for this ask, or null. Omitted, the ask's default applies. */
  typedDefault ?: (idHash: string) => string | null;
  /** True when an expiry here submitted this ask's unsent text. Omitted, no expiry did. */
  submittedAtExpiry ?: (idHash: string) => boolean;
}

// ---------------------------------------------------------------------------
// Implementation
// ---------------------------------------------------------------------------

interface QueueUpdatePayload {
  queue_name      ?: string;
  value           ?: number;
  // Optional `notification` field signals "new notification arrived" path.
  notification    ?: ServerNotificationFields;
  // Optional `unplayed_count` signals queue resync (count-only update).
  unplayed_count  ?: number;
}

// Subset of server NotificationItem.to_dict() fields the store reads.
// Server-side defined in `src/cosa/rest/notification_fifo_queue.py` (NotificationItem.to_dict).
//
// `| null` marks every field to_dict() emits as None when the sender did not supply it.
// A fire-and-forget /api/notify from a sender with no voice persona carries 19 null keys
// (measured 2026-09-10 from the real producer). Before these were typed nullable,
// normalize() copied them whenever they were `!== undefined`, so a null reached code that
// read through it: `voice_persona.voice_id` threw inside the TTS-intent emit (nothing was
// spoken) and `prediction_hint.confidence` threw inside the card render. EventBus swallows
// listener throws, so both were silent. Keep this list in step with to_dict().
interface ServerNotificationFields {
  id_hash             ?: string;
  id                  ?: string;
  message             ?: string;
  title               ?: string | null;
  sender_id           ?: string | null;
  // R5 (2026-07-01) — control-notification discriminator + payload. The server
  // sends `notification_type` (legacy reads `type || notification_type`,
  // notifications.js:5855); neither survives normalize(), so the session_topic
  // intercept reads them off the RAW field here, before normalization.
  notification_type   ?: string;
  type                ?: string;
  session_name        ?: string | null;
  // Row 4f320c27 — the structured side-channel. Carries a broadcast ack's whole
  // identity; raw-only, like session_name, so it is read before normalization.
  payload             ?: unknown;
  timestamp           ?: string;       // ISO string — normalized to ms epoch
  response_requested  ?: boolean;       // → action_required
  response_type       ?: Notification["response_type"] | null;
  response_options    ?: unknown;       // { questions: [...] } dict — read by parseResponseQuestions
  response_default    ?: string | null;
  timeout_seconds     ?: number | null; // when present, sets expires_at
  // Phase 5 D-B (2026-05-05) — server-emitted renderer-surfaced fields.
  voice_persona       ?: VoicePersona | null;
  abstract            ?: string | null;
  progress_group_id   ?: string | null;
  was_expired         ?: boolean;
  time_display        ?: string;
  prediction_hint     ?: PredictionHint | null;   // WP14 (F8) — thumbs-vote training-signal source
  // F0-d (2026-07-02) — TTS-intent gate fields. RAW-ONLY: normalize() drops all
  // three, so the store_notification_tts_intent emit reads them off the RAW
  // notification here (same pattern as the session_topic discriminator above).
  // `priority` gates the emit (high/urgent); `tts_raw` selects the ttsText
  // derivation (contextualized unless true); `suppress_ding` is carried for
  // completeness but does NOT gate speech (Tiberius ruling — see the emit site).
  priority            ?: string;
  suppress_ding       ?: boolean;
  tts_raw             ?: boolean;
  // Row 92076977: the server stamps this on a quiet worker's notifications. It lowers `high` to
  // `medium` for the speech gate. `urgent` still speaks.
  worker_quiet        ?: boolean;
}

interface ResponsePayload {
  id_hash         ?: string;
  notification_id ?: string;            // legacy alt
  response_value  ?: unknown;           // the answer as posted: a string, or { value }
  responded_at    ?: string;            // sent only when no asker was waiting
  timestamp       ?: string;
}

interface ExpiredPayload {
  id_hash         ?: string;
  notification_id ?: string;
  dismissed       ?: boolean;   // the user dismissed the card, so no default was taken
}

/**
 * Builds the spoken text for a notification, prefixing urgent ones with "Urgent!".
 *
 * Other priorities return the message unchanged. Only the TTS intent emit uses it.
 */
function formatTtsMessage( priority: string | undefined, message: string ): string {
  return priority === "urgent" ? `Urgent! ${message}` : message;
}

/**
 * Holds the page's notifications: active list, archive, read state and history.
 *
 * It listens on the event bus, persists read state to storage, and emits change events.
 */
class NotificationStoreImpl implements NotificationStore {
  private readonly bus            : EventBus;
  private readonly storage        : StorageService;
  private readonly setTimeoutFn   : (cb: () => void, ms: number) => unknown;
  private readonly clearTimeoutFn : (id: unknown) => void;
  private readonly nowFn          : () => number;
  // B-3 F3 — resolved on each call, not captured: admin-ness arrives with the auth
  // payload, after the stores are built.
  private readonly isAdmin        : () => boolean;
  private readonly typedDefault   : (idHash: string) => string | null;
  private readonly submittedAtExpiry : (idHash: string) => boolean;

  private active   : Notification[]                = [];
  private archived : Notification[]                = [];
  private byId     : Map<string, Notification>     = new Map();
  // The unread ids, saved across page loads; the count is their number. Only a live arrival adds one (row 550855ec).
  private unreadIds : Set<string>                  = new Set();
  private readonly refusedText = new Map<string, string>();   // unsent text the server refused, by ask id
  // Row 98305d96 — the admin Mine switch mode (legacy's raw key, via `shared`).
  private filterModeState : NotificationFilterMode = DEFAULT_FILTER_MODE;

  // Debounced persistence state.
  private persistTimer : unknown = null;

  // Cold-load history hydration guard (JobStore.historyHydrated precedent).
  private historyHydrated = false;

  // P0 5ebd2aff, ruling 1 — the history window, shared raw with the legacy client.
  private readonly shared : Pick<Storage, "getItem" | "setItem"> | null;
  private windowState     : HistoryWindow;

  // Subscriptions (kept so dispose can unwire if ever needed; primarily used
  // by the lifetime-of-store assumption).
  private readonly unsubscribers : Array<() => void> = [];

  /**
   * Sets up the store from bus, storage, clock, timer and admin-check options.
   *
   * It restores the saved history window, loads persisted state and subscribes to bus events.
   */
  constructor(opts: NotificationStoreOptions) {
    this.bus            = opts.bus;
    this.storage        = opts.storage;
    /* c8 ignore next */ // production-default fallback: globalThis.setTimeout is the runtime browser timer; tests always inject a fake setTimeoutFn for deterministic debounce control.
    this.setTimeoutFn   = opts.setTimeoutFn   ?? ((cb, ms) => globalThis.setTimeout(cb, ms));
    /* c8 ignore next */ // production-default fallback: globalThis.clearTimeout pairs with the setTimeout default above; tests always inject the fake.
    this.clearTimeoutFn = opts.clearTimeoutFn ?? ((id) => globalThis.clearTimeout(id as number));
    /* c8 ignore next */ // production-default fallback: Date.now() is the runtime clock; tests always inject a deterministic nowFn().
    this.nowFn          = opts.nowFn          ?? (() => Date.now());
    this.isAdmin        = opts.isAdmin;
    this.typedDefault   = opts.typedDefault   ?? (() => null);
    this.submittedAtExpiry = opts.submittedAtExpiry ?? (() => false);
    /* c8 ignore next */ // production-default fallback: the browser's localStorage; tests inject sharedStorage.
    this.shared         = opts.sharedStorage !== undefined ? opts.sharedStorage : ( globalThis.localStorage ?? null );
    this.windowState    = parseStoredHistoryWindow(this.shared !== null ? this.shared.getItem(HISTORY_WINDOW_KEY) : null);

    this.filterModeState = this.hydrateFilterMode();
    this.hydrate();
    this.subscribe();
  }

  /**
   * Returns the active notifications, which are not expired or archived.
   */
  list(): ReadonlyArray<Notification> {
    return this.active;
  }

  /**
   * Returns the expired or archived notifications.
   */
  history(): ReadonlyArray<Notification> {
    return this.archived;
  }

  /**
   * Returns how many notifications the user has not yet marked as read.
   */
  unreadCount(): number {
    return this.unreadIds.size;
  }

  /**
   * Marks one notification as read and lowers the unread count.
   *
   * An ID that is unknown or not counted as unread is ignored. Otherwise it schedules a save and emits an update.
   */
  markRead(idHash: string): void {
    if (!this.byId.has(idHash))          return;
    if (!this.unreadIds.delete(idHash))  return;
    this.schedulePersist();
    this.emit("updated", idHash);
  }

  /**
   * Marks every active notification as read and sets the unread count to zero.
   *
   * It does nothing when none are unread, and emits one bulk update event.
   */
  markAllRead(): void {
    if (this.unreadIds.size === 0) return;
    this.unreadIds.clear();
    this.schedulePersist();
    // Single emission for the bulk operation; payload omits id_hash.
    this.bus.emit<StoreNotificationsChangedPayload>({
      type    : "store_notifications_changed",
      payload : { changeKind: "updated" },
      source  : "NotificationStore",
      ts      : this.nowFn(),
    });
  }

  // -------------------------------------------------------------------------
  // Row 98305d96 — the admin Mine switch (a server-side filter) + clear-all primitive
  // -------------------------------------------------------------------------

  /**
   * Returns the notifications the panes should draw, which is the active list.
   */
  visibleEntries(): ReadonlyArray<Notification> {
    return this.active;
  }

  /**
   * Returns the current view mode of the admin Mine switch.
   */
  filterMode(): NotificationFilterMode {
    return this.filterModeState;
  }

  /**
   * Changes the admin view mode, saves it and emits a change event so panes reload.
   *
   * A non-admin caller is refused with a console warning and gets false back.
   */
  setFilterMode(mode: NotificationFilterMode): boolean {
    if ( !this.isAdmin() ) {
      // One line, not a throw: a refused mode change is an expected outcome of a
      // non-admin reaching a control that is not theirs, not an exceptional one.
      console.warn( "[NotificationStore] setFilterMode refused: the view-mode switch is admin-only" );
      return false;
    }
    this.filterModeState = mode;
    this.persistFilterMode();
    // coldHistoryHydration reloads the history for the new mode on this event, and
    // the renderers repaint (F-Sam-BC2: no stale cards).
    this.bus.emit<StoreNotificationsChangedPayload>({
      type    : "store_notifications_changed",
      payload : { changeKind: "filtered" },
      source  : "NotificationStore",
      ts      : this.nowFn(),
    });
    return true;
  }

  /**
   * Reports whether the view mode is "others", meaning the filter is in effect.
   */
  isFilterActive(): boolean {
    return this.filterModeState === "others";
  }

  /**
   * Removes the given notifications from the active list and unread bookkeeping.
   *
   * Unknown IDs are skipped. It emits and saves only when something was removed.
   */
  removeByIdHashes(idHashes: ReadonlyArray<string>): void {
    let removedAny = false;
    for (const idHash of idHashes) {
      const idx = this.active.findIndex(n => n.id_hash === idHash);
      if (idx < 0) continue;   // unknown / already-gone id — skip (partial-failure safe)
      this.active.splice(idx, 1);
      this.byId.delete(idHash);
      this.unreadIds.delete(idHash);   // a removed item stops counting
      removedAny = true;
    }
    if (!removedAny) return;   // nothing matched — no persist, no emit
    this.schedulePersist();
    this.bus.emit<StoreNotificationsChangedPayload>({
      type    : "store_notifications_changed",
      payload : { changeKind: "removed" },
      source  : "NotificationStore",
      ts      : this.nowFn(),
    });
  }

  /**
   * Loads each in-window sender's history from the server and seeds it into the active list.
   *
   * It fetches per sender, skips failed fetches, and reports failure when all of them fail. Live items win over history rows.
   * It emits one hydrated event and leaves unread counts alone.
   */
  async hydrateHistory(api: NotificationHistoryApiClient, opts: HydrateHistoryOptions): Promise<void> {
    if (this.historyHydrated) return;

    // Window filter — client-side equivalent of classic's server-side `hours`
    // on senders-visible (the param only drops senders by last_activity
    // cutoff; counts are unaffected — design note §1 window-equivalence).
    // P0 5ebd2aff ruling 1: "All time" (null) has no cutoff — every sender loads.
    const effectiveHours = opts.effectiveHours;
    const cutoffMs = effectiveHours === null ? null : this.nowFn() - effectiveHours * 3_600_000;
    const inWindow = opts.senders.filter(rec => {
      if (!rec.sender_id) return false;
      if (cutoffMs === null) return true;
      const ts = rec.last_activity !== undefined ? Date.parse(rec.last_activity) : Number.NaN;
      return !Number.isNaN(ts) && ts >= cutoffMs;
    });

    // Per-sender conversation fetch, classic-mirroring params: `hours` =
    // effective window, `anchor` = the sender's last_activity (classic's
    // activity-anchored window loading). Legacy loadSenderConversation
    // (notifications.js:19590-19603) omits each param it has no value for.
    const fetches = inWindow.map(rec => {
      const base   = `/api/notifications/conversation-by-date/${encodeURIComponent(rec.sender_id as string)}/${encodeURIComponent(opts.userEmail)}`;
      const params = new URLSearchParams();
      if (effectiveHours !== null) params.append("hours", String(effectiveHours));
      if (rec.last_activity !== undefined) params.append("anchor", rec.last_activity);
      const query  = params.toString();
      return api.get<Record<string, ReadonlyArray<ServerHistoryRow>>>(query !== "" ? `${base}?${query}` : base);
    });

    // Best-effort batch: a rejected sender fetch is skipped, the rest seed.
    const settled = await Promise.allSettled(fetches);

    // P0 5ebd2aff — "skipped" is only honest while SOMETHING arrived. When every
    // in-window sender fetch was rejected, nothing was measured: report failed
    // (and stay un-hydrated so a retry can run) rather than seed zero rows and
    // let the pane read that as an empty inbox.
    const firstRejection = settled.find((r): r is PromiseRejectedResult => r.status === "rejected");
    if (inWindow.length > 0 && firstRejection !== undefined && settled.every(r => r.status === "rejected")) {
      this.markHistoryHydrationFailed(
        `all ${inWindow.length} sender history requests failed — ${describeRejection(firstRejection.reason)}`,
      );
      return;
    }

    const rows: Notification[] = [];
    for (const result of settled) {
      if (result.status !== "fulfilled") continue;
      for (const dateRows of Object.values(result.value)) {
        for (const raw of dateRows) {
          const norm = this.normalizeHistoryRow(raw);
          if (!norm) continue;
          if (this.byId.has(norm.id_hash)) continue;   // live-first wins
          rows.push(norm);
          // WS2 / C2-d (D3): load-time responded-split. A responded history row
          // carries the user's answer in `response_value.value`; expand it into
          // a synthetic `{id}-response` OUTGOING bubble immediately after the
          // incoming prompt (mirrors legacy notifications.js:14317-14330). This
          // is the F5-independent half — it consumes the answer the server
          // already persisted; the live echo of a freshly-sent reply is F5.
          const outgoing = this.buildOutgoingResponse(raw, norm);
          if (outgoing && !this.byId.has(outgoing.id_hash)) rows.push(outgoing);
        }
      }
    }

    // Seed ascending by ts (cosmetic — the card template re-sorts per date
    // bucket internally; this just keeps active[] roughly chronological).
    rows.sort((a, b) => a.ts - b.ts);
    for (const n of rows) {
      this.active.push(n);
      this.byId.set(n.id_hash, n);
    }

    // NO unread mutation, NO persistence — the localStorage envelope and the
    // per-sender new_count (SenderStore.hydrate) own unread accounting.

    this.historyHydrated = true;
    this.hydrationState  = "done";
    this.hydrationError  = null;
    // Single emission for the whole snapshot — renderer reconciles once.
    this.bus.emit<StoreNotificationsChangedPayload>({
      type    : "store_notifications_changed",
      payload : { changeKind: "hydrated" },
      source  : "NotificationStore",
      ts      : this.nowFn(),
    });
  }

  /**
   * Reports whether the history has been loaded into the store.
   */
  isHistoryHydrated(): boolean {
    return this.historyHydrated;
  }

  // P0 5ebd2aff — cold-load hydration state (see the interface docstring).
  private hydrationState : HistoryHydrationState = "idle";
  private hydrationError : string | null         = null;

  /**
   * Returns the cold-load state of the history: idle, loading, done or failed.
   */
  historyHydrationState(): HistoryHydrationState {
    return this.hydrationState;
  }

  /**
   * Returns the failure reason of the last history load, or null when there is none.
   */
  historyHydrationError(): string | null {
    return this.hydrationError;
  }

  /**
   * Sets the hydration state to loading, clears any error and emits a state change.
   */
  markHistoryHydrationLoading(): void {
    this.hydrationState = "loading";
    this.hydrationError = null;
    this.emitHydrationState();
  }

  /**
   * Sets the hydration state to failed with the given reason and emits a state change.
   */
  markHistoryHydrationFailed(reason: string): void {
    this.hydrationState = "failed";
    this.hydrationError = reason;
    this.emitHydrationState();
  }

  private emitHydrationState(): void {
    this.bus.emit<StoreNotificationsChangedPayload>({
      type    : "store_notifications_changed",
      payload : { changeKind: "hydration_state" },
      source  : "NotificationStore",
      ts      : this.nowFn(),
    });
  }

  // P0 5ebd2aff, ruling 1 — history window (see the interface docstrings).
  /**
   * Returns the current history time window the user has chosen.
   */
  historyWindow(): HistoryWindow {
    return this.windowState;
  }

  /**
   * Changes the history window, saves it to shared storage and emits a change event.
   *
   * Setting the value already in force does nothing.
   */
  setHistoryWindow(w: HistoryWindow): void {
    if (w === this.windowState) return;   // legacy: unchanged → skip the reload
    this.windowState = w;
    if (this.shared !== null) this.shared.setItem(HISTORY_WINDOW_KEY, serializeHistoryWindow(w));
    this.bus.emit<StoreNotificationsChangedPayload>({
      type    : "store_notifications_changed",
      payload : { changeKind: "history_window" },
      source  : "NotificationStore",
      ts      : this.nowFn(),
    });
  }

  /**
   * Drops the active list and returns hydration to idle so history can load again.
   *
   * It emits a history reset event.
   */
  resetHistoryHydration(): void {
    for (const n of this.active) this.byId.delete(n.id_hash);
    this.active          = [];
    this.historyHydrated = false;
    this.hydrationState  = "idle";
    this.hydrationError  = null;
    this.bus.emit<StoreNotificationsChangedPayload>({
      type    : "store_notifications_changed",
      payload : { changeKind: "history_reset" },
      source  : "NotificationStore",
      ts      : this.nowFn(),
    });
  }

  /**
   * Writes any pending delayed save to storage immediately, for tests.
   */
  flushPersistenceForTesting(): void {
    if (this.persistTimer !== null) {
      this.clearTimeoutFn(this.persistTimer);
      this.persistTimer = null;
      this.persistNow();
    }
  }

  /**
   * Cancels the pending save timer and unsubscribes from the bus, for tests.
   */
  /* c8 ignore start */ // Test-only cleanup helper; not exercised in production wiring.
  disposeForTesting(): void {
    if (this.persistTimer !== null) {
      this.clearTimeoutFn(this.persistTimer);
      this.persistTimer = null;
    }
    for (const off of this.unsubscribers) off();
  }
  /* c8 ignore stop */

  // -------------------------------------------------------------------------
  // Hydration on construct
  // -------------------------------------------------------------------------

  private hydrate(): void {
    const env = this.storage.getJSON<UnreadCountEnvelope>(STORAGE_KEY, STORAGE_SCHEMA_VERSION);
    if (env !== null && Array.isArray(env.ids)) {
      this.unreadIds = new Set(env.ids);
    }
    // Emit a "hydrated" change so renderers can paint the unread badge from
    // localStorage immediately, without waiting for the first WS frame.
    this.bus.emit<StoreNotificationsChangedPayload>({
      type    : "store_notifications_changed",
      payload : { changeKind: "hydrated" },
      source  : "NotificationStore",
      ts      : this.nowFn(),
    });
  }

  // -------------------------------------------------------------------------
  // Subscriptions
  // -------------------------------------------------------------------------

  private subscribe(): void {
    this.unsubscribers.push(
      this.bus.on<QueueUpdatePayload>("notification_queue_update", (e) => this.onQueueUpdate(e)),
    );
    this.unsubscribers.push(
      this.bus.on<ResponsePayload>("notification_responded", (e) => this.onResponded(e)),
    );
    this.unsubscribers.push(
      this.bus.on<OperatorMessageSentPayload>("operator_message_sent", (e) => this.onOperatorMessageSent(e.payload)),
    );
    this.unsubscribers.push(
      this.bus.on<ExpiredPayload>("notification_expired", (e) => this.onExpired(e)),
      this.bus.on<{ id_hash: string; text: string }>("store_typed_default_refused", (e) => this.onTypedDefaultRefused(e.payload.id_hash, e.payload.text)),
    );
    this.unsubscribers.push(
      this.bus.on<{ ts?: number }>("sys_time_update", () => this.sweepExpired()),
    );
  }

  // -------------------------------------------------------------------------
  // Reducers
  // -------------------------------------------------------------------------

  private onQueueUpdate(e: LupinEvent<QueueUpdatePayload>): void {
    const env = e.payload;
    if (!env.notification) {
      // Resync-only update — server reports queue_size + unplayed_count but
      // no new notification. We do NOT trust the server's unplayed_count over
      // our local unread bookkeeping (different semantics: server-side
      // "played" vs client-side "user acknowledged"). No-op.
      return;
    }
    // R5 — `session_topic` is control metadata, not a message: route the name
    // to SenderStore via the bus and DO NOT card it (legacy notifications.js:5862
    // "skip history card"). The discriminator + session_name are raw-only fields
    // (dropped by normalize()), so intercept here, BEFORE normalization.
    const raw  = env.notification;
    const kind = raw.notification_type ?? raw.type;
    if (kind === "session_topic") {
      if (raw.sender_id != null && raw.session_name != null) {
        this.bus.emit<SessionTopicPayload>({
          type   : "session_topic",
          payload: { sender_id: raw.sender_id, session_name: raw.session_name },
          source : "notification-store",
          ts     : this.nowFn(),
        });
      }
      return;
    }
    // Row 4f320c27 M1 — a broadcast ack is CONTROL METADATA, NOT A MESSAGE, and is
    // intercepted here for exactly the reasons session_topic is, one clause up. The
    // server sends it with `message: ""` and the whole identity in `payload`;
    // normalize() rejects an empty message AND drops raw-only fields, so an ack that
    // reached it would be destroyed twice over. Routed to AckStore via the bus and
    // NOT carded — a tally element is not a history entry.
    //
    // Loosening normalize()'s empty-message check instead would let every genuinely
    // malformed message through, on the live AND hydration paths, to accommodate one
    // type that should never have arrived there.
    if (kind === COMMONS_BROADCAST_ACK_TYPE) {
      const payload = raw.payload;
      if (payload != null && typeof payload === "object" &&
          typeof (payload as BroadcastAckPayload).broadcast_id === "string") {
        this.bus.emit<BroadcastAckPayload>({
          type   : COMMONS_BROADCAST_ACK_TYPE,
          payload: payload as BroadcastAckPayload,
          source : "notification-store",
          ts     : this.nowFn(),
        });
      }
      return;
    }
    const norm = this.normalize(env.notification);
    if (!norm) return;

    if (this.byId.has(norm.id_hash)) {
      // Idempotent re-arrival — server may re-emit on reconnect. Don't dupe
      // unread count; emit "updated" so renderer can repaint timestamps.
      this.byId.set(norm.id_hash, norm);
      // Replace in active array preserving position.
      const idx = this.active.findIndex(n => n.id_hash === norm.id_hash);
      if (idx >= 0) this.active[idx] = norm;
      this.emit("updated", norm.id_hash);
      return;
    }

    this.active.push(norm);
    this.byId.set(norm.id_hash, norm);
    // Per Pass 1 F3: every arrival bumps unread (no addressed-to-self
    // discrimination is feasible client-side without an addressee field).
    this.unreadIds.add(norm.id_hash);
    // A Set iterates in insertion order, so the first id is the oldest.
    if (this.unreadIds.size > MAX_UNREAD_IDS) this.unreadIds.delete(this.unreadIds.values().next().value as string);
    this.schedulePersist();
    this.emit("added", norm.id_hash);

    // ── F0-d — TTS producer seam ──────────────────────────────────────────
    // Emit store_notification_tts_intent for SPOKEN new-arrivals so the boot
    // wire can enqueue them onto TtsQueueStore. Emitting HERE (only reached via
    // the byId.has ELSE, i.e. a genuinely-new id) gives dedup for free — a
    // re-arrival returns above and never re-speaks. onQueueUpdate is the
    // LIVE-only path (hydrate()/hydrateHistory() never call it), so a cold-load
    // history rehydrate emits ZERO intents by construction.
    //
    // SPEC (Tiberius ruling 2026-07-02, sustained on primary-artifact grounds —
    // Clayton reviews this against legacy line numbers, NOT memento §6):
    //   • GATE = priority ∈ {high, urgent} ONLY. Legacy enqueues TTS for ALL
    //     high/urgent (job-card notifications.js:5917-5942; fire-and-forget
    //     :5985-6017); suppress_ding affects the ding + enqueue-delay only,
    //     never speech (confirmed firsthand: manager closing-turn notifies send
    //     suppress_ding=True + priority=high and ARE heard). Deliberately NO
    //     suppress_ding condition.
    //   • ttsText = tts_raw === true ? message : formatTtsMessage(...) — the
    //     fire-and-forget default-contextualized derivation (legacy :5987-5989).
    // A quiet worker's `high` is spoken as `medium`, which is not spoken. Its `urgent` is untouched.
    // The multiplexer plays no ding of its own, so the legacy client's kept ding has no counterpart here.
    if ( ( raw.priority === "high" && raw.worker_quiet !== true ) || raw.priority === "urgent" ) {
      // normalize() above guarantees norm.message is a NON-EMPTY string — a
      // message-less frame returns null at `if (!norm) return` before reaching
      // here — so reading norm.message needs no nullish guard and stays typed
      // `string` (priority/tts_raw are raw-only, dropped by normalize, read off raw).
      const ttsText = raw.tts_raw === true ? norm.message : formatTtsMessage( raw.priority, norm.message );
      // 70cbff3e (A1 producer-seam): carry the NORMALIZED action_required flag
      // (norm.action_required === raw.response_requested===true, set at :757) so
      // the downstream TtsQueueItem knows whether this item can enter focus mode.
      this.bus.emit<StoreNotificationTtsIntentPayload>({
        type    : "store_notification_tts_intent",
        // 766bb609: carry the session's persona voice_id (from the normalized
        // voice_persona, set at :770) so the downstream TTS request can speak in
        // the sender's own voice. OMITTED when the notification has no persona
        // (byte-identical to the pre-766bb609 payload → server default voice).
        //
        // Row 8105670f: `!= null`, not `!== undefined`. normalize() below already
        // copies this field with `if (raw.voice_persona != null)`, so a null cannot
        // reach here today and this changes no behaviour — it is written so the
        // guard stands on its own rather than on a correct-but-distant caller.
        // Row 275e5c57 is what that dependency cost the last time it was implicit.
        payload : {
          id_hash         : norm.id_hash,
          ttsText,
          priority        : raw.priority,
          action_required : norm.action_required,
          ...( norm.voice_persona != null ? { voice_id: norm.voice_persona.voice_id } : {} ),
        },
        source  : "notification-store",
        ts      : this.nowFn(),
      });
    }

    // A finished podcast's abstract carries a Play Here link: let the page start it (row 802c94d3). Same live-only
    // path as the TTS intent above, so a history reload never starts a podcast and a re-arrival never starts it twice.
    const playHere = firstPlayHereLink( norm.abstract );
    if ( playHere !== null ) {
      this.bus.emit<StorePodcastAutoplayIntentPayload>( {
        type    : "store_podcast_autoplay_intent",
        payload : { id_hash: norm.id_hash, embedUrl: playHere, title: playHereTitle( playHere ) },
        source  : "notification-store",
        ts      : this.nowFn(),
      } );
    }
  }

  // An answered ask stays on its sender card as a prompt and a reply, the shape a reload draws (row d0fbb53e).
  private onResponded(e: LupinEvent<ResponsePayload>): void {
    const id = e.payload.id_hash ?? e.payload.notification_id;
    if (!id) return;
    const n = this.byId.get(id);
    if (!n) return;
    if (n.responded) return;

    const updated: Notification = { ...n, responded: true };
    this.byId.set(id, updated);
    const idx = this.active.findIndex(x => x.id_hash === id);
    if (idx < 0) {
      this.emit("updated", id);
      return;
    }
    this.active[idx] = updated;

    const raw   = e.payload.response_value;
    const value = typeof raw === "string" ? raw : (raw as { value?: unknown } | null | undefined)?.value;
    // Unsent text posted by an expiry is filed by the expiry, as the default that applied.
    if (typeof value !== "string" || value === "" || this.byId.has(`${id}-response`) || this.submittedAtExpiry(id)) {
      this.emit("updated", id);
      return;
    }
    const prompt: Notification = { ...updated, action_required: false };
    delete prompt.expires_at;
    const answeredAt = Date.parse(e.payload.responded_at ?? e.payload.timestamp ?? "");
    const reply: Notification = {
      id_hash         : `${id}-response`,
      ts              : Number.isNaN(answeredAt) ? this.nowFn() : answeredAt,
      sender_id       : n.sender_id,
      message         : formatReplyText(value),
      action_required : false,
      direction       : "outgoing",
    };
    this.active.splice(idx, 1, prompt, reply);
    this.byId.set(id, prompt);
    this.byId.set(reply.id_hash, reply);
    if (this.unreadIds.delete(id)) this.schedulePersist();
    this.emit("added", reply.id_hash);
  }

  private onExpired(e: LupinEvent<ExpiredPayload>): void {
    const id = e.payload.id_hash ?? e.payload.notification_id;
    if (!id) return;
    this.expireToHistory(id, undefined, e.payload.dismissed !== true);
  }

  // The server applied the ask's own default, so the reply and the history entry say that one.
  private onTypedDefaultRefused(idHash: string, text: string): void {
    this.refusedText.set(idHash, text);   // the reply may not be filed yet
    const idx = this.active.findIndex(n => n.id_hash === `${idHash}-response`);
    if (idx < 0) return;
    const applied = (this.byId.get(idHash) as Notification).default_value || "none";
    const reply: Notification = { ...(this.active[idx] as Notification), message: this.expiredReplyText(idHash, applied) };
    this.active[idx] = reply;
    this.byId.set(reply.id_hash, reply);
    const filed = this.archived.findIndex(n => n.id_hash === idHash);
    this.archived[filed] = { ...(this.archived[filed] as Notification), expired_default: formatReplyText(applied) };
    this.emit("updated", reply.id_hash);
  }

  private expiredReplyText(idHash: string, applied: string): string {
    const refused = this.refusedText.get(idHash);
    const note    = refused === undefined || refused === applied ? "" : ` (typed text not delivered: ${refused})`;
    return `[Default: ${formatReplyText(applied)}]${note}`;
  }

  private sweepExpired(): void {
    const now = this.nowFn();
    for (const n of [...this.active]) {   // snapshot — expireToHistory mutates active
      if (n.expires_at !== undefined && n.expires_at < now) {
        this.expireToHistory(n.id_hash, "local-sweep", true);
      }
    }
  }

  // An unanswered action-required entry is archived as expired, with the default that applied:
  // legacy notifications.js files `[Default: <response_default || 'none'>]` marked expired.
  // It also stays on its sender card as a prompt and a reply, the shape a reload draws (row 431fa814).
  private expireToHistory(idHash: string, source: "local-sweep" | undefined, tookDefault: boolean): void {
    if (!this.byId.has(idHash)) return;
    // Was it already in history? Idempotent if the active array doesn't
    // contain it any more.
    const idx = this.active.findIndex(n => n.id_hash === idHash);
    if (idx < 0) return;
    let n = this.active[idx] as Notification;
    // The prompt kept on the card is still in `active`, so a second expiry finds it here.
    if (this.archived.some(a => a.id_hash === idHash)) return;
    // An ask already filed with its answer stays on the card.
    if (this.byId.has(`${idHash}-response`)) return;
    // The typed text makes the server call the ask answered, possibly before this expiry arrives.
    const typed = this.typedDefault(idHash);
    if (tookDefault && n.action_required && (n.responded !== true || typed !== null)) {
      const applied = typed ?? (n.default_value || "none");
      const prompt: Notification = { ...n, action_required: false };
      delete prompt.expires_at;
      const reply: Notification = {
        id_hash         : `${idHash}-response`,
        ts              : this.nowFn(),
        sender_id       : n.sender_id,
        message         : this.expiredReplyText(idHash, applied),
        action_required : false,
        direction       : "outgoing",
        was_expired     : true,
      };
      n = { ...n, was_expired: true, expired_default: formatReplyText(applied) };
      this.active.splice(idx, 1, prompt, reply);
      this.byId.set(idHash, prompt);
      this.byId.set(reply.id_hash, reply);
    } else {
      this.active.splice(idx, 1);
    }
    this.archived.push(n);
    // The byId map retains the entry — history queries can still look up by id.

    // Unread bookkeeping: an item moving to history shouldn't keep counting
    // toward unread.
    if (this.unreadIds.delete(idHash)) {
      this.schedulePersist();
    }

    if (source) {
      this.bus.emit<StoreNotificationsChangedPayload>({
        type    : "store_notifications_changed",
        payload : { changeKind: "expired", id_hash: idHash, source },
        source  : "NotificationStore",
        ts      : this.nowFn(),
      });
    } else {
      this.emit("expired", idHash);
    }
  }

  // -------------------------------------------------------------------------
  // Field normalization (server contract → client interface)
  // -------------------------------------------------------------------------

  // Hydration variant of normalize() for conversation-by-date rows. Differs
  // deliberately from the live normalizer (design note §2):
  //   - identity comes from the DB row `id` (the cross-surface dedupe key)
  //   - action_required is FORCED false — historical action-required rows
  //     (state responded/expired) paint as plain conversation messages and
  //     never resurrect in the live AR pane
  //   - expires_at is NEVER set — historical rows must not feed the
  //     sys_time_update local sweep
  //   - DB-null optionals (title/abstract/progress_group_id/time_display
  //     arrive as null) are copied only when they are strings
  // The operator's own message to a seat, filed on the seat's card in the legacy entry's shape
  // (notifications.js `_addSentMessageToHistory`). It does not count as unread. It takes the stored
  // row's id, so the history load and this live entry are one entry.
  private onOperatorMessageSent(p: OperatorMessageSentPayload): void {
    // A history load may have brought the stored row in already.
    if (p.notification_id !== undefined && this.byId.has(p.notification_id)) return;
    const sender_id = p.sender_ids.find(id => this.active.some(n => n.sender_id === id)) ?? (p.sender_ids[0] as string);
    const stem      = `cc-voice-${sender_id.split("#")[1]}-${this.nowFn()}`;
    // Two sends inside one millisecond must not share an id.
    let id_hash = p.notification_id ?? stem;
    for (let i = 2; this.byId.has(id_hash); i++) id_hash = `${stem}-${i}`;
    const entry: Notification = {
      id_hash,
      ts              : this.nowFn(),
      sender_id,
      message         : p.message,
      action_required : false,
      direction       : "outgoing",
    };
    if (p.delivered === false) entry.not_delivered = true;
    this.active.push(entry);
    this.byId.set(id_hash, entry);
    this.emit("added", id_hash);
  }

  private normalizeHistoryRow(raw: ServerHistoryRow): Notification | null {
    if (!raw.id || typeof raw.id !== "string") return null;
    if (!raw.message || typeof raw.message !== "string") return null;

    const ts = raw.timestamp ? Date.parse(raw.timestamp) : Number.NaN;
    if (Number.isNaN(ts)) return null;

    const norm: Notification = {
      id_hash         : raw.id,
      ts,
      sender_id       : typeof raw.sender_id === "string" ? raw.sender_id : "",
      message         : raw.message,
      action_required : false,
    };
    if (typeof raw.title === "string")             norm.title             = raw.title;
    if (typeof raw.abstract === "string")          norm.abstract          = raw.abstract;
    if (typeof raw.progress_group_id === "string") norm.progress_group_id = raw.progress_group_id;
    if (typeof raw.time_display === "string")      norm.time_display      = raw.time_display;
    // The user's own stored message to the seat.
    if (raw.operator_sent === true)                norm.direction         = "outgoing";
    if (raw.not_delivered === true)                norm.not_delivered     = true;
    return norm;
  }

  // WS2 / C2-d (D3): build the synthetic OUTGOING reply for a responded history
  // row, mirroring legacy notifications.js:14317-14330 — the user's answer in
  // `response_value.value` becomes a `{id}-response` outgoing bubble timestamped
  // at `responded_at` (falls back to the prompt's ts). Returns null for the
  // common prompt-only case (no/empty response value), so non-responded rows are
  // untouched. An ask that expired
  // with no default gets a `[Default: none]` bubble. `incoming` is the already-normalized prompt (supplies sender_id +
  // the id_hash stem + the ts fallback).
  private buildOutgoingResponse(raw: ServerHistoryRow, incoming: Notification): Notification | null {
    const rv = raw.response_value;
    const value = rv !== null && typeof rv === "object" && typeof (rv as { value?: unknown }).value === "string"
      ? (rv as { value: string }).value
      : "";
    // An ask that expired with nothing stored took no default. A dismissed one stores its source, so it is not this.
    const noDefault = raw.state === "expired" && raw.response_requested === true && (rv === null || rv === undefined);
    if (value === "" && !noDefault) return null;
    // The server stamps source "timeout_default" on a default it applied at expiry.
    const timedOut = noDefault || (rv as { source?: unknown }).source === "timeout_default";
    const respondedAt = typeof raw.responded_at === "string" ? Date.parse(raw.responded_at) : Number.NaN;
    const reply: Notification = {
      id_hash         : `${incoming.id_hash}-response`,
      ts              : Number.isNaN(respondedAt) ? incoming.ts : respondedAt,
      sender_id       : incoming.sender_id,
      message         : timedOut ? `[Default: ${formatReplyText(value) || "none"}]` : formatReplyText(value),
      action_required : false,
      direction       : "outgoing",
    };
    if (timedOut) reply.was_expired = true;
    return reply;
  }

  private normalize(raw: ServerNotificationFields): Notification | null {
    const id_hash = raw.id_hash ?? raw.id;
    if (!id_hash || typeof id_hash !== "string") return null;
    if (!raw.message || typeof raw.message !== "string") return null;

    const ts = raw.timestamp ? Date.parse(raw.timestamp) : this.nowFn();
    if (Number.isNaN(ts)) return null;

    const norm: Notification = {
      id_hash,
      ts,
      sender_id       : raw.sender_id ?? "",
      message         : raw.message,
      action_required : raw.response_requested === true,
    };
    // `!= null` skips both absent and null: the server sends null for anything the sender
    // did not supply, and every reader of the normalized fields treats "present" as usable.
    if (raw.title != null)            norm.title         = raw.title;
    if (raw.response_type != null)    norm.response_type = raw.response_type;
    const questions = parseResponseQuestions(raw.response_options);
    if (questions.length > 0)         norm.questions     = questions;
    if (raw.response_default != null) norm.default_value = raw.response_default;
    if (raw.timeout_seconds != null && raw.response_requested === true) {
      norm.expires_at = ts + raw.timeout_seconds * 1000;
    }
    // Phase 5 D-B (2026-05-05) — copy renderer-surfaced fields when present.
    if (raw.voice_persona != null)           norm.voice_persona     = raw.voice_persona;
    if (raw.abstract != null)                norm.abstract          = raw.abstract;
    if (raw.progress_group_id != null)       norm.progress_group_id = raw.progress_group_id;
    if (raw.was_expired !== undefined)       norm.was_expired       = raw.was_expired;
    if (raw.time_display !== undefined)      norm.time_display      = raw.time_display;
    if (raw.prediction_hint != null)         norm.prediction_hint   = raw.prediction_hint;
    return norm;
  }

  // -------------------------------------------------------------------------
  // Persistence (debounced)
  // -------------------------------------------------------------------------

  private schedulePersist(): void {
    if (this.persistTimer !== null) {
      this.clearTimeoutFn(this.persistTimer);
    }
    this.persistTimer = this.setTimeoutFn(() => {
      this.persistTimer = null;
      this.persistNow();
    }, PERSIST_DEBOUNCE_MS);
  }

  private persistNow(): void {
    const env: UnreadCountEnvelope = {
      ids        : [ ...this.unreadIds ],
      lastSeenTs : this.nowFn(),
    };
    this.storage.setJSON<UnreadCountEnvelope>(STORAGE_KEY, env, STORAGE_SCHEMA_VERSION);
  }

  // Row 98305d96 — the mode lives under legacy's raw key (notifications.js
  // QUEUE_FILTER_PREF_KEY), so either client's last choice is the other's. Anything but
  // a valid mode — absent, stale, or no localStorage at all — reads as "own", legacy's
  // default (initializeFilterUI).
  private hydrateFilterMode(): NotificationFilterMode {
    const raw = this.shared !== null ? this.shared.getItem(FILTER_MODE_KEY) : null;
    return raw === "own" || raw === "others" || raw === "all" ? raw : DEFAULT_FILTER_MODE;
  }

  private persistFilterMode(): void {
    if (this.shared !== null) this.shared.setItem(FILTER_MODE_KEY, this.filterModeState);
  }

  // -------------------------------------------------------------------------
  // Single-id emission helper
  // -------------------------------------------------------------------------

  private emit(changeKind: NotificationChangeKind, idHash: string): void {
    this.bus.emit<StoreNotificationsChangedPayload>({
      type    : "store_notifications_changed",
      payload : { changeKind, id_hash: idHash },
      source  : "NotificationStore",
      ts      : this.nowFn(),
    });
  }
}

// ---------------------------------------------------------------------------
// Factory — production code constructs via createNotificationStore.
// ---------------------------------------------------------------------------

/**
 * Build the store.
 *
 * It reads the saved filter mode and history window and subscribes to the bus at once.
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line.
export function createNotificationStore(opts: NotificationStoreOptions): NotificationStore {
  return new NotificationStoreImpl(opts);
}
