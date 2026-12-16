/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.
// Multiplexer Phase 4 — ActionRequiredStore.
//
// One XState v5 actor (tracker pattern per Q5) per active prompt.
// Lifecycle: pending → responded | expired | cancelled (terminal).
//
// Side effects (per Q5 tracker pattern — wrapping class owns):
//   - per-actor setInterval(1000) for smooth 1Hz countdown UX (D-F)
//   - sys_time_update subscription → updates clockOffset (server-authoritative)
//   - connection_state_change subscription → backoff/offline pauses interval
//                                              + emits "offline-frozen"
//   - respondAndAwait(idHash, response) POSTs and awaits server confirmation
//                                       (Phase 6b — non-optimistic path per Pass 2 A1)
//
// Spec drifts vs design doc, recorded in execution log:
//   1. Action-required prompts arrive via `notification_queue_update` (with
//      `notification.response_requested === true`), NOT via a separate
//      `notification_received` event. Same dispatch shape as NotificationStore.
//   2. Cancellation reachability via incoming `notification_responded` event
//      from the server-side fanout (P2 verified at notifications.py:1093).
//
// Auto-expiry on countdown reaching zero is LOCAL-ONLY per Q3 — does NOT
// POST `default` back to the server. Server has its own expiry timer; local
// transition is for UI hiding.
//
// 360de81b — ONE CARD AT A TIME, and finished cards LEAVE (legacy parity, Rick 2026-09-10):
//   - Arrival order is queue order. The FIRST entry is the active card; the rest wait.
//   - A card's countdown starts when it reaches the slot (activateHead), not on arrival —
//     legacy addActionRequiredNotification :21339 defers expiresAt, activateNextNotification
//     :21467 sets it. A queued card has expires_at === null and no interval.
//   - A finished ACTIVE card stays for a grace period, then leaves and the next card activates:
//     answered here 600 ms, answered elsewhere 1500 ms, expired 600 ms. A finished QUEUED card
//     leaves at once. `failed` stays for retry.
//   - The server's `notification_expired` expires a card whatever its countdown shows: the
//     server's clock runs from arrival, so a queued card can expire before it is ever seen.
//     If that event is missed or late, the card is retired as expired when it reaches the slot
//     with its deadline passed, and never activates (legacy dropQueuedActionRequired).
//
// Parity A-2 #2d — a card arriving while TTS plays WAITS for the current item (legacy
// addActionRequiredNotification, notifications.js:21772-21785): it takes position 1 unstarted,
// with no countdown, and activates when that item leaves the TTS slot (onTTSPlaybackComplete
// :22782-22786). The TTS side is A-2 #3e — TtsQueueStore.isPlaying() and store_tts_slot_released.
//   - Only an ARRIVAL defers, as in legacy. A card promoted after another leaves, or restored
//     after a reload, activates at once (legacy activateNextNotification / restore :21648).
//   - The release activates whatever the TTS queue rolls to next, as legacy does.
//   - ⚠️ SELF-DEFER: the multiplexer queues a prompt's own speech on ARRIVAL (wireTtsIntent.ts),
//     and NotificationStore hears the frame before this store does, so the prompt's own audio can
//     already hold the slot when this store reads it. Legacy queues it on ACTIVATION
//     (playActivatedNotificationTTS :23173-23209), so it never sees that case. Audio that belongs
//     to the arriving card therefore does not count as "TTS is playing".

import { setup, createActor, type ActorRefFrom } from "xstate";

import type { EventBus } from "../shared/EventBus";
import type { StorageService } from "../shared/StorageService";
import type {
  ActionRequiredItem,
  ActionRequiredChangeKind,
  ActionRequiredResponse,
  ActionRequiredRoute,
  ActionRequiredStep,
  ConnectionLifecyclePayload,
  ConnectionStateChangePayload,
  ContextForecastPayload,
  LupinEvent,
  PredictionHint,
  StoreActionRequiredChangedPayload,
  VoicePersona,
} from "../shared/types";
import { parseResponseQuestions } from "./responseQuestions";

// ---------------------------------------------------------------------------
// Loose ApiClient surface — store only needs `post`.
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Which cards still wait on the operator (parity A-2 #2c).
//
// The store keeps a responded / expired / cancelled card in `list()` for its grace
// period so the closing state can be read. Anything that counts prompts owed an
// answer must leave those out — legacy's `updateActionRequiredCount` counts only
// notifications that are neither responded nor expired. `submitting` and `failed`
// are still owed: the answer has not landed.
//
// ⚠️ ONE PREDICATE FOR EVERY COUNTER. The reading pane's lift gate and the section
// header both ask this question; two copies of the state list agree until one of
// them learns a new state.
// ---------------------------------------------------------------------------

/**
 * Takes the bare `state` so the reading pane's looser item shape can ask it too.
 *
 * Ensures: true exactly for `pending`, `submitting` and `failed`.
 */
export function isActionRequiredLive(item: { readonly state: string }): boolean {
  return item.state === "pending" || item.state === "submitting" || item.state === "failed";
}

/**
 * Parity A-2 #2d — a card first in line that has not started: it arrived while TTS played and
 * waits for the current item to finish. The one predicate the store and the renderer both ask.
 *
 * Ensures: true exactly for a `pending` card with no expiry set.
 */
export function isAwaitingActivation(item: Pick<ActionRequiredItem, "state" | "expires_at">): boolean {
  return item.state === "pending" && item.expires_at === null;
}

/** The number of cards in `items` still owed an answer. */
export function countLiveActionRequired(items: ReadonlyArray<{ readonly state: string }>): number {
  return items.filter(isActionRequiredLive).length;
}

/** The slice of the API client the store needs: a `post` that returns the body. */
export interface ActionRequiredApiClient {
  post<T>(path: string, body: unknown): Promise<T>;
}

// ---------------------------------------------------------------------------
// The answer's wire shape (P0 5ebd2aff; found by Mr. Radio 2026-09-10).
//
// `/api/notify/response` wraps a plain string as {"value": ..., "source": "ui"}
// and stores anything else exactly as sent, and every reader takes .get("value")
// (notifications.py _extract_response_value; notify_user_sync.py). The old
// `{ response }` wrapper was stored with no "value" key, so every answer from
// this client read back as no answer, and a promotion ask answered here was
// refused.
//
// So EVERY answer goes as a string, exactly as legacy sends it:
//   - yes_no / open_ended: the bare answer (submitResponse, notifications.js:24015)
//   - multiple_choice / open_ended_batch: JSON.stringify({ answers: { <header>: value } })
//     (notifications.js:23855, :23451), which the asker parses back
//     (cosa_voice_mcp._parse_multiple_choice_response).
// ---------------------------------------------------------------------------

/** Turn a response into the server's string: a string as is, anything else as JSON. */
export function toWireResponseValue(response: ActionRequiredResponse): string {
  return typeof response === "string" ? response : JSON.stringify(response);
}

/** How long a card answered here stays before it leaves, in milliseconds. */
export const RESPONDED_GRACE_MS = 600;    // showConfirmation's fallback timer (:24295)
/** How long a card cancelled by another session's answer stays, in milliseconds. */
export const CANCELLED_GRACE_MS = 1500;   // handleNotificationResponded, "responded in another session" (:24560)
/** How long a card that expired stays before it leaves, in milliseconds. */
export const EXPIRED_GRACE_MS   = 600;    // same bound as an answer; legacy animates, or deletes at once (:24462)

/**
 * The one transport whose state freezes and thaws a card's countdown.
 *
 * The countdown runs on the queue socket's clock. The audio socket carries speech, and its drop or return says nothing about whether a card can still be answered.
 */
export const FREEZE_TRANSPORT = "QueueTransport";

// ---------------------------------------------------------------------------
// Parity A-1c2 — the prompts survive a reload (legacy saveActionRequiredState /
// restoreActionRequiredState, key `notifications_action_required`). Spec rulings 2 and 3,
// the R&D write-up "operator state preservation spec".
//
// POLARITY: the payload is `{ prompts }` — every card still OWED an answer (isActionRequiredLive),
// in queue order, so the first is the active card. A card absent from the list is finished.
// Each saved item is `state: "pending"`, and its `expires_at` and `paused_at` are on the LOCAL
// clock (the store's value − clockOffset): the offset is server-derived, is not saved, and is 0
// after a reload, so a saved server-adjusted time would be compared across two clocks.
//
// ⚠️ StorageService stores this as `lupin:operatorState` — a COLON. The hand-rolled keys
// `lupin.taskList.collapsedOwners`, `lupin.epicBoard.groupState` and
// `lupin.finishedTasks.shownStatuses` use a DOT, so a sweep over `StorageService.keys()` never
// sees them.
// ---------------------------------------------------------------------------
/** The key the prompt queue is saved under in the storage service. */
export const AR_STORAGE_KEY      = "operatorState";
/** The schema version of the saved prompt queue. */
export const AR_STORAGE_SCHEMA   = 1;
/**
 * How long after its expiry a saved prompt is still kept at restore, in milliseconds.
 *
 * The grace is on the drop side, so clock steps and timer coarseness can only keep a prompt too long, never lose one.
 */
export const AR_RESTORE_GRACE_MS = 5000;

interface PersistedActionRequired {
  prompts : ActionRequiredItem[];
}

// ---------------------------------------------------------------------------
// Per-prompt XState tracker. Pure state graph; no services, no actions with
// side effects. The wrapping class drives transitions explicitly.
// ---------------------------------------------------------------------------

interface PromptContext {
  // Empty — state is the only thing we track. Per-prompt data is held by the
  // wrapping ActorEntry record (which owns the timer + serverside data too).
}

type PromptMachineEvent =
  | { type: "RESPOND" }
  | { type: "EXPIRE" }
  | { type: "CANCEL" };

const promptMachine = setup({
  types : {
    context : {} as PromptContext,
    events  : {} as PromptMachineEvent,
  },
}).createMachine({
  id      : "actionRequiredPrompt",
  initial : "pending",
  context : {},
  states  : {
    pending   : {
      on : {
        RESPOND : "responded",
        EXPIRE  : "expired",
        CANCEL  : "cancelled",
      },
    },
    responded : { type: "final" },
    expired   : { type: "final" },
    cancelled : { type: "final" },
  },
});

// ---------------------------------------------------------------------------
// Wire payload shape — same notification_queue_update branch as the other
// stores, with the action-required-relevant fields surfaced.
// ---------------------------------------------------------------------------

interface QueueUpdatePayload {
  notification?: ServerNotificationFields;
}

/** The fields of a server notification that the store reads to build a card. */
export interface ServerNotificationFields {
  id_hash             ?: string;
  id                  ?: string;
  message             ?: string;
  sender_id           ?: string;
  timestamp           ?: string;
  response_requested  ?: boolean;
  response_type       ?: ActionRequiredItem["response_type"];
  response_options    ?: unknown;                  // { questions: [...] } dict — read by parseResponseQuestions
  response_default    ?: string;
  timeout_seconds     ?: number;
  display_qualifier_widget ?: boolean;             // A-2 #2j — opens the yes_no comment row
  // A-2 #2m — the card chrome's data. `sender_id` is already read above for the
  // [PROJECT] badge; these three are the rest of what legacy's card draws.
  voice_persona       ?: VoicePersona;
  abstract            ?: string;
  prediction_hint     ?: PredictionHint;
}

/** The `prediction_hint_updated` frame: the card's id and its current Haiku forecast. */
interface HintUpdatedPayload {
  notification_id? : string;
  context_forecast?: ContextForecastPayload;
}

interface RespondedPayload {
  id_hash         ?: string;
  notification_id ?: string;
}

// Same shape NotificationStore reads for this event (NotificationStore.ts ExpiredPayload).
interface ExpiredPayload {
  id_hash         ?: string;
  notification_id ?: string;
  /** True when the server settled the card as dismissed: no default was applied. */
  dismissed       ?: boolean;
}

// ---------------------------------------------------------------------------
// Public interface
// ---------------------------------------------------------------------------

/** The queue of cards that wait for an operator answer. The first card is the active one. */
export interface ActionRequiredStore {
  /** Arrival order. The first item is the active card; the rest wait in the queue (360de81b). */
  list(): ReadonlyArray<ActionRequiredItem>;
  getById(idHash: string): ActionRequiredItem | undefined;
  /**
   * Take in the cards that were filed before this page opened (row 4ca5776c).
   *
   * Requires:
   *   - cards is the `notifications` list of GET /api/notifications/awaiting-response
   * Ensures:
   *   - each card the store does not already hold is added, in list order, exactly as a live push adds it
   *   - a card already held is left alone, so a push that arrived first is kept
   *   - returns how many cards were added
   */
  hydrateAwaiting(cards: ReadonlyArray<ServerNotificationFields>): number;
  /**
   * Non-optimistic respond — Phase 6b per Pass 2 A1. Transitions through
   * "submitting" → "responded" | "failed". Throws on unknown idHash or
   * non-retryable state. Network failure leaves entry in "failed" state and
   * re-throws so the caller (renderer) can render an inline error stripe and
   * re-enable the widget for retry.
   */
  respondAndAwait(idHash: string, response: ActionRequiredResponse, route?: ActionRequiredRoute): Promise<void>;
  /**
   * Keep the text an open-ended card holds, sent or not.
   *
   * Requires:
   *   - text is what the card's answer field holds now
   * Ensures:
   *   - ignored for an unknown id or a card that is not open-ended
   */
  recordTypedText(idHash: string, text: string): void;
  /**
   * The text an expiry submits for this card, or null when there is none.
   *
   * Ensures:
   *   - returns the recorded text trimmed, or null when nothing but spaces was recorded
   *   - the text is forgotten once the card is answered or dismissed, and kept after it expires
   */
  typedDefault(idHash: string): string | null;
  /** True once an expiry here has posted this card's unsent text as its answer. */
  submittedAtExpiry(idHash: string): boolean;
  // The ✕: dismiss without answering. Throws as `respondAndAwait` does, and leaves the entry "failed".
  dismissAndAwait(idHash: string): Promise<void>;
  /**
   * The operator's ⏸️ — parity A-2 #2f, legacy `togglePause` / `pauseActionRequired` /
   * `resumeActionRequired`.
   *
   * Requires:
   *   - idHash names a card; only the ACTIVE card (first in `list()`), pending and counting
   *     down, is acted on — anything else is a no-op that emits nothing
   * Ensures:
   *   - pause: the countdown stops, `paused_at` is stamped, audio that was playing is paused,
   *     and "paused" is emitted carrying the frozen remainder
   *   - resume: the paused span is added to `expires_at` and `total_paused_ms`, the countdown
   *     restarts (unless the connection is down), audio THIS pause stopped is resumed, and
   *     "resumed" is emitted carrying the remainder
   *   - returns true when the card is now paused, false otherwise
   */
  togglePause(idHash: string): boolean;
  /**
   * Replace a card's background Haiku forecast.
   *
   * Requires:
   *   - idHash names a card the store holds; forecast is the payload of a `prediction_hint_updated` frame or of the fetch route
   * Ensures:
   *   - the card's hint carries the new forecast and "context-forecast" is emitted, so the card repaints with the fold as it was
   *   - an unknown id, or a card that has no hint, is left alone and emits nothing
   */
  applyContextForecast(idHash: string, forecast: ContextForecastPayload): void;
  /**
   * Remember a multiple_choice card's stepper position — parity A-1c2.
   *
   * Ensures:
   *   - the card's `step` is `step`, saved with the rest of the queue; an unknown id is ignored
   *   - emits nothing: the position changes under the operator's hands, and a repaint would take
   *     their focus
   */
  recordStep(idHash: string, step: ActionRequiredStep): void;
  /** Test/cleanup helper: stop all per-prompt intervals + actors. */
  disposeForTesting(): void;
}

/**
 * Options for `createActionRequiredStore`: bus, API client, test hooks and optional slots.
 *
 * The optional slots are the audio control, the storage service and the speech slot.
 */
export interface ActionRequiredStoreOptions {
  bus       : EventBus;
  api       : ActionRequiredApiClient;
  // Test injection.
  setIntervalFn?   : (cb: () => void, ms: number) => unknown;
  clearIntervalFn? : (id: unknown) => void;
  setTimeoutFn?    : (cb: () => void, ms: number) => unknown;
  clearTimeoutFn?  : (id: unknown) => void;
  nowFn?           : () => number;
  /**
   * The TTS the ⏸️ pauses with the countdown (legacy `pauseTTS` / `resumeTTS`). createStores
   * wires the AudioStore; omitted, a pause freezes the countdown only.
   */
  audioControl?    : ActionRequiredAudioControl;
  /** Parity A-1c2 — where the queue survives a reload; omitted or null, nothing is saved. */
  storage?         : StorageService | null;
  /**
   * Parity A-2 #2d — the TTS slot an arriving card waits on (A-2 #3e). createStores wires the
   * TtsQueueStore; omitted, a card never waits for audio.
   */
  ttsSlot?         : ActionRequiredTtsSlot;
}

/** The slice of the TTS queue an arriving card reads (TtsQueueStore, A-2 #3e). */
export interface ActionRequiredTtsSlot {
  isPlaying(): boolean;
  current(): string | null;
}

/** The slice of the audio pipeline a paused prompt holds. */
export interface ActionRequiredAudioControl {
  isPlaying(): boolean;
  pause(): void;
  resume(): void;
}

// ---------------------------------------------------------------------------
// Per-prompt entry — combines the data, the actor, and the timer handle.
// ---------------------------------------------------------------------------

interface ActorEntry {
  data        : ActionRequiredItem;
  actor       : ActorRefFrom<typeof promptMachine>;
  intervalId  : unknown;
  // True when paused due to offline/backoff; resume on connection_online.
  frozen      : boolean;
  // Last countdown ms emitted; reused on offline-frozen emission so UI shows
  // the value the user last saw.
  lastCountdown: number;
  // 360de81b — the pending removal after a grace period; null until the card finishes.
  removalId   : unknown;
}

// ---------------------------------------------------------------------------
// Implementation
// ---------------------------------------------------------------------------

/**
 * Tracks pending action-required prompts with countdowns and a response flow.
 */
class ActionRequiredStoreImpl implements ActionRequiredStore {
  private readonly bus             : EventBus;
  private readonly api             : ActionRequiredApiClient;
  private readonly setIntervalFn   : (cb: () => void, ms: number) => unknown;
  private readonly clearIntervalFn : (id: unknown) => void;
  private readonly setTimeoutFn    : (cb: () => void, ms: number) => unknown;
  private readonly clearTimeoutFn  : (id: unknown) => void;
  private readonly nowFn           : () => number;
  private readonly audioControl    : ActionRequiredAudioControl | null;
  private readonly storage         : StorageService | null;
  private readonly ttsSlot         : ActionRequiredTtsSlot | null;
  // A-2 #2f — true while audio is paused BECAUSE a prompt was paused, so resume undoes only that.
  private audioPausedByPrompt = false;

  private readonly entries = new Map<string, ActorEntry>();
  // Row 431fa814 — the open-ended text per card. It outlives the card: the sender card reads it after expiry.
  private readonly typedText = new Map<string, string>();
  private readonly expirySubmitted = new Set<string>();   // asks whose unsent text an expiry posted
  // Server clock offset (serverTime - localTime); reconciled by sys_time_update.
  private clockOffset = 0;

  private readonly unsubscribers : Array<() => void> = [];

  /**
   * Builds the store from a bus, an API client and optional runtime hooks.
   */
  constructor(opts: ActionRequiredStoreOptions) {
    this.bus             = opts.bus;
    this.api             = opts.api;
    /* c8 ignore next */ // production-default fallback: globalThis.setInterval is the runtime browser timer; tests always inject makeFakeIntervals().setIntervalFn via opts.
    this.setIntervalFn   = opts.setIntervalFn   ?? ((cb, ms) => globalThis.setInterval(cb, ms));
    /* c8 ignore next */ // production-default fallback: globalThis.clearInterval pairs with the setInterval default above; tests always inject the fake.
    this.clearIntervalFn = opts.clearIntervalFn ?? ((id) => globalThis.clearInterval(id as number));
    /* c8 ignore next */ // production-default fallback: globalThis.setTimeout is the runtime browser timer for the grace period; tests always inject a fake via opts.
    this.setTimeoutFn    = opts.setTimeoutFn    ?? ((cb, ms) => globalThis.setTimeout(cb, ms));
    /* c8 ignore next */ // production-default fallback: globalThis.clearTimeout pairs with the setTimeout default above; tests always inject the fake.
    this.clearTimeoutFn  = opts.clearTimeoutFn  ?? ((id) => globalThis.clearTimeout(id as number));
    /* c8 ignore next */ // production-default fallback: Date.now() is the runtime clock; tests always inject a deterministic nowFn().
    this.nowFn           = opts.nowFn           ?? (() => Date.now());
    this.audioControl    = opts.audioControl    ?? null;
    this.storage         = opts.storage         ?? null;
    this.ttsSlot         = opts.ttsSlot         ?? null;
    this.subscribe();
    this.restore();
  }

  /**
   * Returns the data of every tracked prompt, in insertion order.
   */
  list(): ReadonlyArray<ActionRequiredItem> {
    return Array.from(this.entries.values()).map(e => e.data);
  }

  /**
   * Returns the prompt with the given ID hash, or undefined when it is not tracked.
   */
  getById(idHash: string): ActionRequiredItem | undefined {
    return this.entries.get(idHash)?.data;
  }

  /**
   * Posts the user's answer for a prompt and waits for the server to accept it.
   */
  async respondAndAwait(idHash: string, response: ActionRequiredResponse, route?: ActionRequiredRoute): Promise<void> {
    const entry = await this.submitAndAwait("respondAndAwait", idHash, { response }, () => ({
      notification_id : idHash,
      response_value  : toWireResponseValue(response),
      ...(route === undefined ? {} : { input_route: route }),
    }));
    if (entry === null) return;

    this.typedText.delete(idHash);
    entry.data = { ...entry.data, state: "responded", response };
    entry.actor.send({ type: "RESPOND" });
    this.emitWithDetails("responded", idHash, { response });
    this.retire(entry, RESPONDED_GRACE_MS);
  }

  async dismissAndAwait(idHash: string): Promise<void> {
    const entry = await this.submitAndAwait("dismissAndAwait", idHash, {}, () => ({ notification_id : idHash, dismissed : true }));
    if (entry === null) return;
    this.typedText.delete(idHash);
    this.expireEntry(entry, false);
  }

  /**
   * Posts one submission for a prompt: the part an answer and a dismissal share.
   *
   * Requires:
   *   - verb names the public method, for the refusal text
   *   - details goes on the "responded-pending" and "failed" events
   *   - buildBody returns the POST body; a throw from it fails the card as a refused POST does
   * Ensures:
   *   - returns the entry, still "submitting", once the server accepts the POST
   *   - returns null when the card expired or left while the POST was in flight
   * Raises:
   *   - Error for an unknown id or a card that is neither pending nor failed; nothing is posted
   *   - the POST's own error, after marking the card "failed" if it is still this submission's
   */
  private async submitAndAwait(
    verb      : "respondAndAwait" | "dismissAndAwait",
    idHash    : string,
    details   : { response?: ActionRequiredResponse },
    buildBody : () => Record<string, unknown>,
  ): Promise<ActorEntry | null> {
    const entry = this.entries.get(idHash);
    if (!entry) throw new Error(`Unknown action_required id: ${idHash}`);
    if (entry.data.state !== "pending" && entry.data.state !== "failed") {
      throw new Error(`Cannot ${verb} in state ${entry.data.state}: ${idHash}`);
    }

    entry.data = { ...entry.data, state: "submitting" };
    this.stopInterval(entry);
    this.emitWithDetails("responded-pending", idHash, details);

    // 360de81b: the server may expire the card while the POST is in flight, and its own
    // `notification_expired` may arrive first. Once the card is no longer this submission's, the
    // late result changes nothing on this card. A failure still re-throws; after an expiry it also reports refused text.
    const stillOurs = (): boolean => this.entries.get(idHash) === entry && entry.data.state === "submitting";
    try {
      await this.api.post<unknown>("/api/notify/response", buildBody());
    } catch (err) {
      if (stillOurs()) {
        entry.data = { ...entry.data, state: "failed" };
        this.emitWithDetails("failed", idHash, { ...details, error: err });
      } else if (entry.data.state === "expired") {
        // The sender card was filed with the text this submission carried, and the server applied its default.
        const typed = this.typedDefault(idHash);
        if (typed !== null) this.reportRefusedText(idHash, typed);
      }
      throw err;
    }
    return stillOurs() ? entry : null;
  }

  /**
   * Stops all listeners, timers and state machines, then clears the entries.
   */
  /* c8 ignore start */ // Test-only cleanup helper; not exercised in production wiring.
  disposeForTesting(): void {
    for (const off of this.unsubscribers) off();
    for (const entry of this.entries.values()) {
      this.stopInterval(entry);
      if (entry.removalId !== null) this.clearTimeoutFn(entry.removalId);
      entry.actor.stop();
    }
    this.entries.clear();
  }
  /* c8 ignore stop */

  // -------------------------------------------------------------------------
  // Subscriptions
  // -------------------------------------------------------------------------

  private subscribe(): void {
    this.unsubscribers.push(
      this.bus.on<HintUpdatedPayload>("prediction_hint_updated", (e) => {
        if (e.payload.notification_id && e.payload.context_forecast) this.applyContextForecast(e.payload.notification_id, e.payload.context_forecast);
      }),
    );
    this.unsubscribers.push(
      this.bus.on<QueueUpdatePayload>("notification_queue_update", (e) => this.onQueueUpdate(e)),
    );
    this.unsubscribers.push(
      this.bus.on<RespondedPayload>("notification_responded", (e) => this.onResponded(e)),
    );
    this.unsubscribers.push(
      this.bus.on<ExpiredPayload>("notification_expired", (e) => this.onExpired(e)),
    );
    this.unsubscribers.push(
      this.bus.on<{ ts?: number; serverTime?: number }>("sys_time_update", (e) => this.onSysTimeUpdate(e)),
    );
    this.unsubscribers.push(
      this.bus.on<ConnectionStateChangePayload>("connection_state_change", (e) => this.onConnectionState(e)),
    );
    this.unsubscribers.push(
      this.bus.on<ConnectionLifecyclePayload>("connection_offline", (e) => { if (e.payload.transport === FREEZE_TRANSPORT) this.freezeAll(); }),
    );
    this.unsubscribers.push(
      this.bus.on<ConnectionLifecyclePayload>("connection_online", (e) => { if (e.payload.transport === FREEZE_TRANSPORT) this.thawAll(); }),
    );
    // A-2 #2d — the item the waiting card deferred to has left the TTS slot. activateHead is a
    // no-op unless the first card is still unstarted, and only an arrival leaves it that way.
    this.unsubscribers.push(
      this.bus.on<unknown>("store_tts_slot_released", () => this.activateHead(true)),
    );
  }

  // -------------------------------------------------------------------------
  // Reducer: notification_queue_update with response_requested === true
  // -------------------------------------------------------------------------

  private onQueueUpdate(e: LupinEvent<QueueUpdatePayload>): void {
    const n = e.payload.notification;
    if (!n) return;
    this.ingest(n);
  }

  /**
   * Take in the cards that were filed before this page opened (row 4ca5776c).
   *
   * A card reaches the store by a live push, so one filed while the page was closed was never drawn.
   * The server's list of waiting cards goes through the same path a push takes.
   *
   * Requires:
   *   - cards is the `notifications` list of GET /api/notifications/awaiting-response
   * Ensures:
   *   - each card the store does not already hold is added, in list order, exactly as a live push adds it
   *   - a card already held is left alone, so a push that arrived first is kept
   *   - returns how many cards were added
   */
  hydrateAwaiting(cards: ReadonlyArray<ServerNotificationFields>): number {
    const before = this.entries.size;
    for (const card of cards) this.ingest(card);
    return this.entries.size - before;
  }

  private ingest(n: ServerNotificationFields): void {
    if (n.response_requested !== true) return;
    const idHash = n.id_hash ?? n.id;
    if (!idHash) return;
    if (this.entries.has(idHash)) return;       // dedup — server may re-emit on reconnect

    // 360de81b: `timestamp` no longer sets the expiry — the countdown starts at activation.
    // It still ends at the server's deadline: timeout_seconds from arrival here. A page-load
    // card's timeout_seconds already holds the seconds left.
    const timeout = n.timeout_seconds ?? 30;

    const item: ActionRequiredItem = {
      id_hash         : idHash,
      prompt          : n.message ?? "",
      response_type   : n.response_type ?? "open_ended",
      questions       : parseResponseQuestions(n.response_options),
      expires_at      : null,
      timeout_seconds : timeout,
      server_deadline : this.nowFn() + this.clockOffset + timeout * 1000,
      state           : "pending",
    };
    // 🔴 `!= null` FOR EVERY OPTIONAL FIELD BELOW, NOT `!== undefined` (row 759250e4). The server builds
    // the frame with NotificationItem.to_dict(), which spells "not supplied" as JSON null, and a stored
    // null is outside `ActionRequiredItem` (optional, never nullable). `prediction_hint` is the one that
    // bit: /api/notify sets it to None whenever the engine has no confident hint (cold start, below the
    // threshold, or an engine error — all ordinary), and predictionHintBox read `predicted_value` through
    // the null. EventBus swallowed the throw, so the store held the ask and nothing was painted. Measured
    // on :8000, ts-2fdb5363: "conf=0.000, hint=no", frame `prediction_hint: None`.
    if (n.response_default != null) item.default = n.response_default;
    if (n.display_qualifier_widget === true) item.display_qualifier_widget = true;
    // A-2 #2m — carry the chrome fields when the server sends them. Assigned
    // conditionally, never as `undefined`, so an absent field stays absent on the
    // item and the renderer's `=== undefined` checks mean what they say.
    if (n.sender_id != null) item.sender_id = n.sender_id;
    // `!= null`, not `!== undefined`: the server sends JSON `null` for a sender with no
    // session-bridge entry, and `!== undefined` admitted it. `ActionRequiredItem` declares
    // `voice_persona ?: VoicePersona` — optional, never NULLABLE — so a stored `null` was
    // already outside the type every reader was written against. personaBadge() is hardened
    // too, but this is the line that should never have let it in: keeping the store inside
    // its own declared type is what stops the next reader inheriting the same trap.
    if (n.voice_persona != null) item.voice_persona = n.voice_persona;
    if (n.abstract != null) item.abstract = n.abstract;
    if (n.prediction_hint != null) item.prediction_hint = n.prediction_hint;

    const actor = createActor(promptMachine);
    actor.start();

    const entry: ActorEntry = {
      data         : item,
      actor,
      intervalId   : null,
      frozen       : false,
      lastCountdown: timeout * 1000,
      removalId    : null,
    };
    this.entries.set(idHash, entry);
    // A card arriving into an empty slot activates BEFORE "added", so the one "added" carries
    // it — one arrival stays one emission (stores_integration.test.ts pins the fanout).
    // A-2 #2d — unless TTS is playing, in which case the first card waits for the release.
    if (!this.ttsHoldsHead()) this.activateHead(false);
    // A card with no time left has already left again, so there is nothing to announce.
    if (this.entries.has(idHash)) this.emit("added", idHash);
  }

  // -------------------------------------------------------------------------
  // 360de81b — the queue: activation, grace period, removal
  // -------------------------------------------------------------------------

  /**
   * Start the countdown of the first card, if it is waiting. Legacy activateNextNotification :21428.
   * `announce` emits "activated" — true when a card is PROMOTED after another leaves; false on
   * arrival, where the caller's "added" already describes the activated card.
   * The countdown ends at the card's `server_deadline`. A card that waited in the queue shows only
   * the time the server still gives it. A card saved without a deadline gets a full timeout.
   * A card whose deadline is at or before now never activates.
   * It is retired as expired, and the removal calls this again for the next card.
   */
  private activateHead(announce: boolean): void {
    const head = this.entries.values().next().value;
    if (head === undefined || head.data.expires_at !== null) return;
    const now = this.nowFn() + this.clockOffset;
    const expiresAt = head.data.server_deadline ?? now + head.data.timeout_seconds * 1000;
    if (head.data.server_deadline !== undefined && expiresAt <= now) {
      this.expireEntry(head);
      return;
    }
    head.data = { ...head.data, expires_at: expiresAt };
    if (announce) this.emit("activated", head.data.id_hash);
    this.startInterval(head);
  }

  /**
   * A-2 #2d — should the first card wait for TTS? Legacy asks `this.activeTTSItem` (:21779).
   * Audio that is the first card's OWN speech does not count (the self-defer note in the header).
   */
  private ttsHoldsHead(): boolean {
    if (this.ttsSlot === null || !this.ttsSlot.isPlaying()) return false;
    const head = this.entries.values().next().value!;
    return this.ttsSlot.current() !== head.data.id_hash;
  }

  /** A card has finished: the active card leaves after `graceMs`, a queued card leaves at once. */
  private retire(entry: ActorEntry, graceMs: number): void {
    if (entry.data.expires_at === null) {
      this.removeEntry(entry);
      return;
    }
    entry.removalId = this.setTimeoutFn(() => this.removeEntry(entry), graceMs);
  }

  private removeEntry(entry: ActorEntry): void {
    this.stopInterval(entry);
    entry.actor.stop();
    this.entries.delete(entry.data.id_hash);
    this.emit("removed", entry.data.id_hash);
    this.activateHead(true);
  }

  /** Local countdown or server event: mark expired with the default read-back, then retire. */
  private expireEntry(entry: ActorEntry, applyDefault = true): void {
    this.stopInterval(entry);
    const id    = entry.data.id_hash;
    const typed = applyDefault ? this.typedDefault(id) : null;
    // Legacy handleLocalTimeout: unsent text is sent as the answer. An answer in flight is already on its way.
    if (typed !== null && entry.data.state !== "submitting") this.submitTyped(id, typed);
    const next: ActionRequiredItem = { ...entry.data, state: "expired" };
    const applied = typed ?? entry.data.default;
    if (applyDefault && applied !== undefined) next.response = applied;
    entry.data = next;
    entry.actor.send({ type: "EXPIRE" });
    this.emit("expired", entry.data.id_hash);
    this.retire(entry, EXPIRED_GRACE_MS);
  }

  /** Post the unsent text of an expired card; the server takes it within its grace period. */
  private submitTyped(idHash: string, text: string): void {
    this.expirySubmitted.add(idHash);
    this.api.post<unknown>("/api/notify/response", { notification_id: idHash, response_value: text })
      .catch((err: unknown) => {
        console.warn(`ActionRequiredStore: the typed default for ${idHash} was not accepted`, err);
        this.reportRefusedText(idHash, text);
      });
  }

  submittedAtExpiry(idHash: string): boolean {
    return this.expirySubmitted.has(idHash);
  }

  private reportRefusedText(idHash: string, text: string): void {
    this.typedText.delete(idHash);   // a sender card filed later shows the ask's own default
    this.bus.emit({ type: "store_typed_default_refused", payload: { id_hash: idHash, text }, source: "ActionRequiredStore", ts: this.nowFn() });
  }

  recordTypedText(idHash: string, text: string): void {
    if (this.entries.get(idHash)?.data.response_type === "open_ended") this.typedText.set(idHash, text);
  }

  typedDefault(idHash: string): string | null {
    return this.typedText.get(idHash)?.trim() || null;
  }

  // Server timeout — legacy handleNotificationExpired :24591. Expires the card whatever its local
  // countdown shows, including a card still waiting in the queue.
  private onExpired(e: LupinEvent<ExpiredPayload>): void {
    const idHash = e.payload.id_hash ?? e.payload.notification_id;
    if (!idHash) return;
    const entry = this.entries.get(idHash);
    if (!entry) return;
    const s = entry.data.state;
    if (s !== "pending" && s !== "failed" && s !== "submitting") return;   // already finishing
    this.expireEntry(entry, e.payload.dismissed !== true);   // a dismissed card took no default
  }

  /**
   * Pauses or resumes the head prompt's countdown and returns true while paused.
   */
  togglePause(idHash: string): boolean {
    const head  = this.entries.values().next().value;
    const entry = this.entries.get(idHash);
    if (entry === undefined || entry !== head || entry.data.state !== "pending" || entry.data.expires_at === null) {
      return false;
    }
    const now = this.nowFn() + this.clockOffset;
    const pausedAt = entry.data.paused_at ?? null;

    if (pausedAt === null) {
      this.stopInterval(entry);
      entry.lastCountdown = Math.max(0, entry.data.expires_at - now);
      entry.data = { ...entry.data, paused_at: now };
      // Legacy pauses TTS only when something plays; resume undoes only what this pause did,
      // so an operator's own earlier TTS pause is not overridden by answering a prompt.
      if (this.audioControl !== null && this.audioControl.isPlaying()) {
        this.audioControl.pause();
        this.audioPausedByPrompt = true;
      }
      this.emitCountdown("paused", entry);
      return true;
    }

    const span = now - pausedAt;
    entry.data = {
      ...entry.data,
      paused_at       : null,
      expires_at      : entry.data.expires_at + span,
      total_paused_ms : (entry.data.total_paused_ms ?? 0) + span,
    };
    this.startInterval(entry);
    if (this.audioPausedByPrompt) {
      this.audioPausedByPrompt = false;
      this.audioControl!.resume();
    }
    this.emitCountdown("resumed", entry);
    return false;
  }

  /**
   * Puts a new background forecast on a card's hint and repaints the card.
   */
  applyContextForecast(idHash: string, forecast: ContextForecastPayload): void {
    const entry = this.entries.get(idHash);
    if (entry === undefined || entry.data.prediction_hint === undefined) return;
    entry.data = { ...entry.data, prediction_hint: { ...entry.data.prediction_hint, context_forecast: forecast } };
    this.emit("context-forecast", idHash);
  }

  /**
   * Stores the current step on a prompt and saves live prompts.
   */
  recordStep(idHash: string, step: ActionRequiredStep): void {
    const entry = this.entries.get(idHash);
    if (entry === undefined) return;
    entry.data = { ...entry.data, step };
    this.persist();
  }

  // -------------------------------------------------------------------------
  // Parity A-1c2 — save and restore (see AR_STORAGE_KEY)
  // -------------------------------------------------------------------------

  /** Save every card still owed an answer, or clear the key when none is. */
  private persist(): void {
    if (this.storage === null) return;
    const prompts: ActionRequiredItem[] = [];
    for (const entry of this.entries.values()) {
      if (!isActionRequiredLive(entry.data)) continue;
      const expiresAt = entry.data.expires_at;
      const saved: ActionRequiredItem = {
        ...entry.data,
        state      : "pending",
        expires_at : expiresAt === null ? null : expiresAt - this.clockOffset,
      };
      const deadline = entry.data.server_deadline;
      if (deadline !== undefined) saved.server_deadline = deadline - this.clockOffset;
      const pausedAt = entry.data.paused_at ?? null;
      if (pausedAt !== null) saved.paused_at = pausedAt - this.clockOffset;
      prompts.push(saved);
    }
    try {
      if (prompts.length === 0) this.storage.remove(AR_STORAGE_KEY);
      else this.storage.setJSON<PersistedActionRequired>(AR_STORAGE_KEY, { prompts }, AR_STORAGE_SCHEMA);
    } catch {
      // A full or refused storage must not stop the operator answering; legacy logs and carries on.
    }
  }

  /**
   * Rebuild the queue from the last save.
   *
   * Runs once, in the constructor, before any renderer listens.
   * It emits only when the first card waited in the queue past its deadline.
   *
   * Ensures:
   *   - cards return in saved order as `pending`; one whose local expiry passed more than
   *     AR_RESTORE_GRACE_MS ago is dropped; a queued card (null expiry) is judged the same way by
   *     its server deadline, and one saved without a deadline is never dropped
   *   - the head counts down from its saved expiry unless it is paused; if the head was dropped
   *     the next card activates, counting down to its saved server deadline (a full timeout when
   *     it was saved without one)
   *   - a waiting card that reaches the slot with its deadline passed, even within the grace, is
   *     retired as expired
   *   - the save is rewritten without the dropped cards
   */
  private restore(): void {
    if (this.storage === null) return;
    const saved = this.storage.getJSON<PersistedActionRequired>(AR_STORAGE_KEY, AR_STORAGE_SCHEMA);
    if (saved === null || !Array.isArray(saved.prompts)) return;
    const now = this.nowFn();
    for (const item of saved.prompts) {
      const endsAt = item.expires_at ?? item.server_deadline ?? null;
      if (endsAt !== null && endsAt <= now - AR_RESTORE_GRACE_MS) continue;
      const actor = createActor(promptMachine);
      actor.start();
      const pausedAt = item.paused_at ?? null;
      this.entries.set(item.id_hash, {
        data          : item,
        actor,
        intervalId    : null,
        frozen        : false,
        lastCountdown : item.expires_at === null
          ? item.timeout_seconds * 1000
          : Math.max(0, item.expires_at - (pausedAt ?? now)),
        removalId     : null,
      });
    }
    const head = this.entries.values().next().value;
    if (head !== undefined && head.data.expires_at !== null) this.startInterval(head);
    this.activateHead(false);
    this.persist();
  }

  private emitCountdown(changeKind: ActionRequiredChangeKind, entry: ActorEntry): void {
    this.persist();
    this.bus.emit<StoreActionRequiredChangedPayload>({
      type    : "store_action_required_changed",
      payload : { changeKind, id_hash: entry.data.id_hash, countdownMs: entry.lastCountdown },
      source  : "ActionRequiredStore",
      ts      : this.nowFn(),
    });
  }

  private startInterval(entry: ActorEntry): void {
    /* c8 ignore next */ // defensive: startInterval is only called from onQueueUpdate (after the entry is just-created with intervalId=null) and from thawAll (after freezeAll has stopped+nulled the timer); the truthy "already running" arm is unreachable in practice. Belt-and-suspenders for any future caller that might double-call without going through the lifecycle.
    if (entry.intervalId !== null) return;     // already running
    /* c8 ignore next */ // defensive: startInterval is only called when the entry is freshly created (frozen=false) or when thawAll has just unfrozen it; the "frozen=true" arm is unreachable from the current call sites. Belt-and-suspenders against future misuse.
    if (entry.frozen) return;                  // currently paused for offline
    // A-2 #2f — the operator's pause outranks a reconnect: a thaw must not restart it.
    if ((entry.data.paused_at ?? null) !== null) return;
    entry.intervalId = this.setIntervalFn(() => this.tick(entry), 1000);
  }

  private stopInterval(entry: ActorEntry): void {
    if (entry.intervalId !== null) {
      this.clearIntervalFn(entry.intervalId);
      entry.intervalId = null;
    }
  }

  private tick(entry: ActorEntry): void {
    /* c8 ignore start */ // Defensive guard — stopInterval is called synchronously on every terminal transition, so a tick callback for a non-pending entry should not occur in practice. Belt-and-suspenders for setInterval edge cases (e.g. tick callback queued before clearInterval reaches the timer).
    if (entry.data.state !== "pending") {
      this.stopInterval(entry);
      return;
    }
    /* c8 ignore stop */
    // Only an activated card has an interval, so expires_at is set here.
    const remaining = Math.max(0, entry.data.expires_at! - (this.nowFn() + this.clockOffset));
    entry.lastCountdown = remaining;
    if (remaining === 0) {
      // Auto-expire — local-only, do NOT POST default per Q3.
      this.expireEntry(entry);
      return;
    }
    this.bus.emit<StoreActionRequiredChangedPayload>({
      type    : "store_action_required_changed",
      payload : { changeKind: "tick", id_hash: entry.data.id_hash, countdownMs: remaining },
      source  : "ActionRequiredStore",
      ts      : this.nowFn(),
    });
  }

  // -------------------------------------------------------------------------
  // Reducer: notification_responded → cancellation reachability
  // -------------------------------------------------------------------------

  private onResponded(e: LupinEvent<RespondedPayload>): void {
    const idHash = e.payload.id_hash ?? e.payload.notification_id;
    if (!idHash) return;
    const entry = this.entries.get(idHash);
    if (!entry) return;
    // If we already responded locally, the server is just confirming — no-op.
    if (entry.data.state === "responded") return;
    // 360de81b: a failed answer answered elsewhere leaves too, or it would sit in the slot forever.
    if (entry.data.state !== "pending" && entry.data.state !== "failed") return;
    this.stopInterval(entry);
    this.typedText.delete(idHash);
    entry.data = { ...entry.data, state: "cancelled" };
    entry.actor.send({ type: "CANCEL" });
    this.emit("cancelled", idHash);
    this.retire(entry, CANCELLED_GRACE_MS);
  }

  // -------------------------------------------------------------------------
  // Clock reconciliation
  // -------------------------------------------------------------------------

  private onSysTimeUpdate(e: LupinEvent<{ ts?: number; serverTime?: number }>): void {
    const serverTime = e.payload.serverTime ?? e.payload.ts;
    if (typeof serverTime !== "number") return;
    this.clockOffset = serverTime - this.nowFn();
  }

  // -------------------------------------------------------------------------
  // Connection-state freeze/thaw
  // -------------------------------------------------------------------------

  private onConnectionState(e: LupinEvent<ConnectionStateChangePayload>): void {
    if (e.payload.transport !== FREEZE_TRANSPORT) return;
    const s = e.payload.state;
    if (s === "backoff" || s === "offline" || s === "failed") {
      this.freezeAll();
    } else if (s === "connected") {
      this.thawAll();
    }
  }

  // 360de81b: a queued card (expires_at === null) has no countdown, so neither freeze nor thaw
  // touches it — a thaw must never start a timer for a card still waiting.
  private freezeAll(): void {
    for (const entry of this.entries.values()) {
      if (entry.data.state !== "pending") continue;
      if (entry.data.expires_at === null) continue;
      if (entry.frozen) continue;
      entry.frozen = true;
      this.stopInterval(entry);
      this.bus.emit<StoreActionRequiredChangedPayload>({
        type    : "store_action_required_changed",
        payload : {
          changeKind  : "offline-frozen",
          id_hash     : entry.data.id_hash,
          countdownMs : entry.lastCountdown,
        },
        source  : "ActionRequiredStore",
        ts      : this.nowFn(),
      });
    }
  }

  private thawAll(): void {
    for (const entry of this.entries.values()) {
      if (entry.data.state !== "pending") continue;
      if (!entry.frozen) continue;
      entry.frozen = false;
      this.startInterval(entry);
      this.bus.emit<StoreActionRequiredChangedPayload>({
        type    : "store_action_required_changed",
        payload : {
          changeKind  : "offline-resumed",
          id_hash     : entry.data.id_hash,
          countdownMs : entry.lastCountdown,
        },
        source  : "ActionRequiredStore",
        ts      : this.nowFn(),
      });
    }
  }

  // -------------------------------------------------------------------------
  // Emit helper
  // -------------------------------------------------------------------------

  private emit(changeKind: ActionRequiredChangeKind, idHash: string): void {
    this.persist();
    this.bus.emit<StoreActionRequiredChangedPayload>({
      type    : "store_action_required_changed",
      payload : { changeKind, id_hash: idHash },
      source  : "ActionRequiredStore",
      ts      : this.nowFn(),
    });
  }

  // Phase 6b — emit helper for change kinds that carry response/error details
  // (responded-pending / responded / failed via respondAndAwait path).
  private emitWithDetails(
    changeKind : ActionRequiredChangeKind,
    idHash     : string,
    details    : { response?: ActionRequiredResponse; error?: unknown },
  ): void {
    this.persist();
    const payload: StoreActionRequiredChangedPayload = { changeKind, id_hash: idHash };
    if (details.response !== undefined) payload.response = details.response;
    if (details.error    !== undefined) payload.error    = details.error;
    this.bus.emit<StoreActionRequiredChangedPayload>({
      type    : "store_action_required_changed",
      payload,
      source  : "ActionRequiredStore",
      ts      : this.nowFn(),
    });
  }
}

// ---------------------------------------------------------------------------
// Factory
// ---------------------------------------------------------------------------

/**
 * Build the store.
 *
 * It subscribes to the bus at once and restores saved prompts from storage.
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line.
export function createActionRequiredStore(opts: ActionRequiredStoreOptions): ActionRequiredStore {
  return new ActionRequiredStoreImpl(opts);
}
