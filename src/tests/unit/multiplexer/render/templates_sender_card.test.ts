// Multiplexer Phase 5 — senderCard template tests.
// AC5 floor: ≥3 tests.

import { test, describe, before, beforeEach } from "node:test";
import assert from "node:assert/strict";

import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { renderSenderCard, hexToRgbTriplet, senderStatusGlyph } from "../../../../lupin_app/static/js/multiplexer/render/templates/senderCard";
import type { SenderRecord, Notification, VoicePersona } from "../../../../lupin_app/static/js/multiplexer/shared/types";

before(() => {
  if (typeof globalThis.document === "undefined") {
    GlobalRegistrator.register();
  }
});

beforeEach(() => {
  (globalThis as { marked?: { parse: (s: string) => string } }).marked = {
    parse: (s: string) => `<p>${s}</p>`,
  };
  (globalThis as { DOMPurify?: { sanitize: (s: string) => string } }).DOMPurify = {
    sanitize: (s: string) => s,
  };
});

function makePersona(over: Partial<VoicePersona> = {}): VoicePersona {
  return {
    name     : "Tiberius",
    voice_id : "vid_42",
    icon     : "🦊",
    color    : "#ab1234",
    borrowed : false,
    ...over,
  };
}

function makeSender(over: Partial<SenderRecord> = {}): SenderRecord {
  return {
    sender_id                : "sess_42",
    display_name             : "Test Sender",
    last_active_ts           : Date.UTC(2026, 4, 5, 14, 7),
    unread_count             : 3,
    conversation_mode_active : false,
    ...over,
  };
}

function makeNotification(id: string, ts: number): Notification {
  return {
    id_hash         : id,
    ts,
    sender_id       : "sess_42",
    message         : `msg-${id}`,
    action_required : false,
  };
}

// ---------------------------------------------------------------------------

test("senderCard: data-id-hash matches sender_id (F12); legacy data-sender-id mirrored", () => {
  const card = renderSenderCard(makeSender(), [], { appTimezone: "UTC" });
  assert.equal(card.getAttribute("data-id-hash"), "sess_42");
  assert.equal(card.getAttribute("data-sender-id"), "sess_42");
  assert.ok(card.classList.contains("sender-card"));
});

test("senderCard: voice_persona color applied via style.setProperty (NOT inline style attr)", () => {
  const persona = makePersona({ color: "#ab1234", icon: "🦊" });
  const card = renderSenderCard(makeSender({ voice_persona: persona }), [], { appTimezone: "UTC" });
  assert.equal(card.style.getPropertyValue("--persona-color"), "#ab1234");
  // Lane-2 skin revert (2026-07-02, plan 06 §5): the R4 glyph-only badge is
  // reverted to the legacy inline icon + NAME — icon in `.persona-badge-icon`,
  // name in `.persona-badge-name`. The button + popovertarget are RETAINED, so
  // the popover stays an on-demand affordance (not the sole name surface).
  const badge = card.querySelector(".sender-persona-badge");
  assert.notEqual(badge, null);
  assert.equal(badge!.querySelector(".persona-badge-icon")!.textContent, "🦊");
  assert.equal(badge!.querySelector(".persona-badge-name")!.textContent, "Tiberius");
  assert.equal(badge!.tagName.toLowerCase(), "button", "badge stays a <button> with popovertarget");
  assert.match(badge!.getAttribute("popovertarget") ?? "", /^persona-popover-sess_42/);
});

test("senderCard: groups notifications by date descending; multi-date produces multiple .date-accordion children", () => {
  const ts1 = Date.UTC(2026, 4, 5, 14, 0);   // 2026-05-05
  const ts2 = Date.UTC(2026, 4, 4, 14, 0);   // 2026-05-04
  const card = renderSenderCard(
    makeSender(),
    [ makeNotification("n1", ts1), makeNotification("n2", ts2) ],
    { appTimezone: "UTC" },
  );
  const dates = card.querySelectorAll(".date-accordion");
  assert.equal(dates.length, 2);
  assert.equal(dates[0]!.getAttribute("data-date-key"), "2026-05-05");   // newest first
  assert.equal(dates[1]!.getAttribute("data-date-key"), "2026-05-04");
});

test("senderCard: unread_count > 0 renders .sender-new-count badge reading \"N new\" (A-2 #4)", () => {
  // Legacy: notifications.js:19924 writes `${group.newCount} new`. The bare number this
  // used to assert sits directly beside `(12)`, the message count — two adjacent numbers,
  // one of which silently means something else. The word is the whole parity.
  const card = renderSenderCard(makeSender({ unread_count: 7 }), [], { appTimezone: "UTC" });
  const badge = card.querySelector(".sender-new-count");
  assert.notEqual(badge, null);
  assert.equal(badge!.textContent, "7 new");
});

// ---------------------------------------------------------------------------
// Branch-coverage close-out tests (added 2026-05-06 for the 100% c8 mandate).
// ---------------------------------------------------------------------------

test("senderCard: unread_count === 0 renders no .sender-new-count badge", () => {
  const card = renderSenderCard(makeSender({ unread_count: 0 }), [], { appTimezone: "UTC" });
  assert.ok( card.querySelector(".sender-new-count") === null );
});

// ---------------------------------------------------------------------------
// Worker-badge silencing (Rick 2026-06-24, gap list §6 Decision A/B).
// A managed worker (is_worker=true) sets data-worker on the card and suppresses
// the numeric .sender-new-count (the shared sheet renders a faint pulse instead
// via .sender-stats-group::after). Root / manager sessions keep their count.
// ---------------------------------------------------------------------------

test("senderCard: WORKER (is_worker) sets data-worker on the card AND suppresses .sender-new-count", () => {
  const card = renderSenderCard(makeSender({ unread_count: 7, is_worker: true }), [], { appTimezone: "UTC" });
  assert.equal(card.getAttribute("data-worker"), "true", "card flagged worker for the shared pulse rule");
  assert.ok( card.querySelector(".sender-new-count") === null, "numeric count suppressed for worker" );
  // Number-only suppression — the stats container (pulse anchor) still renders.
  assert.ok( card.querySelector(".sender-stats-group") !== null );
});

test("senderCard: ROOT (is_worker false) keeps the count and carries NO data-worker", () => {
  const card = renderSenderCard(makeSender({ unread_count: 7, is_worker: false }), [], { appTimezone: "UTC" });
  assert.equal(card.getAttribute("data-worker"), null, "root card not flagged");
  const badge = card.querySelector(".sender-new-count");
  assert.notEqual(badge, null);
  assert.equal(badge!.textContent, "7 new");
});

test("senderCard: is_worker undefined (no lineage signal) behaves like a non-worker — count shown", () => {
  const card = renderSenderCard(makeSender({ unread_count: 4 }), [], { appTimezone: "UTC" });
  assert.equal(card.getAttribute("data-worker"), null);
  assert.equal(card.querySelector(".sender-new-count")!.textContent, "4 new");
});

test("senderCard: WORKER with zero unread still flags data-worker (pulse needs it) and shows no count", () => {
  const card = renderSenderCard(makeSender({ unread_count: 0, is_worker: true }), [], { appTimezone: "UTC" });
  assert.equal(card.getAttribute("data-worker"), "true");
  assert.ok( card.querySelector(".sender-new-count") === null );
});

test("senderCard: borrowed persona gets the 'borrowed' class on .sender-persona-badge", () => {
  const card = renderSenderCard(
    makeSender({ voice_persona: makePersona({ borrowed: true }) }),
    [],
    { appTimezone: "UTC" },
  );
  const badge = card.querySelector(".sender-persona-badge");
  assert.notEqual(badge, null);
  assert.ok(badge!.classList.contains("borrowed"));
});

test("senderCard: non-borrowed persona omits the 'borrowed' class", () => {
  const card = renderSenderCard(
    makeSender({ voice_persona: makePersona({ borrowed: false }) }),
    [],
    { appTimezone: "UTC" },
  );
  const badge = card.querySelector(".sender-persona-badge");
  assert.notEqual(badge, null);
  assert.ok(!badge!.classList.contains("borrowed"));
});

test("senderCard: last_active_ts === 0 renders empty .sender-last-activity", () => {
  const card = renderSenderCard(makeSender({ last_active_ts: 0 }), [], { appTimezone: "UTC" });
  const lastEl = card.querySelector(".sender-last-activity");
  assert.notEqual(lastEl, null);
  assert.equal(lastEl!.textContent, "");
});

test("senderCard: empty display_name falls back to sender_id in header (.sender-project-name)", () => {
  const card = renderSenderCard(
    makeSender({ display_name: "", sender_id: "sess_99" }),
    [],
    { appTimezone: "UTC" },
  );
  // WS4/G4 rename-seam closure: the project-label slot is now .sender-project-name
  // (was the mux-only .sender-display-name); content is still display_name.
  const nameEl = card.querySelector(".sender-project-name");
  assert.notEqual(nameEl, null);
  assert.equal(nameEl!.textContent, "sess_99");
  // The old mux-only class must be gone (rename, not add-alongside).
  assert.ok( card.querySelector(".sender-display-name") === null );
});

// ---------------------------------------------------------------------------
// WS4/G4 (Clayton 2026-06-22) — CC-session sender-card HEADER CHROME.
// senderCard.ts now emits the legacy-parity header chrome (status / project-name
// / session block / delete / toggle) in mux idioms (NO inline onclick). Oracle
// proof: this ticks Tier-1 STRUCTURE nodes MISSING→PRESENT without regressing
// the (green) Tier-3 header geometry. The cc-voice-input residual (the real
// ~51px Tier-3 gap) is a SEPARATE slice (coordinated with Rachel/oracle).
// ---------------------------------------------------------------------------

test("senderCard: header emits the always-present chrome (status / project-name / delete / toggle)", () => {
  const card = renderSenderCard(makeSender(), [], { appTimezone: "UTC" });
  const header = card.querySelector(".sender-card-header");
  assert.notEqual(header, null);
  assert.ok( header!.querySelector(".sender-status") !== null, ".sender-status present" );
  assert.ok( header!.querySelector(".sender-project-name") !== null, ".sender-project-name present" );
  assert.ok( header!.querySelector(".sender-delete-btn") !== null, ".sender-delete-btn present" );
  assert.ok( header!.querySelector(".sender-toggle") !== null, ".sender-toggle present" );
  // Mux idiom: NO inline onclick anywhere in the emitted chrome.
  assert.ok( card.querySelector("[onclick]") === null, "no inline onclick (mux idiom)" );
});

test("senderCard: CC session (sender_id with '#') emits the session block", () => {
  const card = renderSenderCard(
    makeSender({ sender_id: "claude.code@lupin.deepily.ai#parity01" }),
    [],
    { appTimezone: "UTC" },
  );
  // S1 (2026-09-10): the `#<sessionHash>` span is back, immediately before the
  // 📋 copy button — legacy parity (notifications.js:18746-18757). It had been
  // dropped as redundant by V10a (ce164056); the parity P0 measured the gap.
  const idSpan = card.querySelector(".sender-session-id");
  assert.ok( idSpan !== null, ".sender-session-id present" );
  assert.equal( idSpan.textContent, "#parity01" );
  assert.ok( idSpan.nextElementSibling?.classList.contains("sender-session-copy") === true, "the id span sits immediately before the copy button" );
  assert.ok( card.querySelector(".sender-session-copy") !== null, ".sender-session-copy present" );
  assert.ok( card.querySelector(".sender-gist-btn") === null, "no gist button" );
  assert.ok( card.querySelector(".sender-session-name") !== null, ".sender-session-name present (empty until the session announces a topic)" );
});

test("senderCard: non-CC sender (no '#') omits the session block (legacy parity)", () => {
  const card = renderSenderCard(
    makeSender({ sender_id: "lupin-arbiter-app-8001" }),
    [],
    { appTimezone: "UTC" },
  );
  assert.ok( card.querySelector(".sender-session-id") === null );
  assert.ok( card.querySelector(".sender-session-copy") === null );
  assert.ok( card.querySelector(".sender-gist-btn") === null );
  assert.ok( card.querySelector(".sender-session-name") === null );
});

// ---------------------------------------------------------------------------
// S4 (2026-09-10) — active / inactive session indicator (legacy
// notifications.js:18759-18762). The renderer decides which card is active and
// passes `isActive`; the template only paints it.
// ---------------------------------------------------------------------------

test("S4: an active card carries .sender-card-active and a filled ● titled Active session", () => {
  const card = renderSenderCard(makeSender(), [], { appTimezone: "UTC", isActive: true });
  assert.ok( card.classList.contains("sender-card-active") );
  const dot = card.querySelector(".sender-active-indicator")!;
  assert.equal( dot.textContent, "●" );
  assert.equal( dot.getAttribute("title"), "Active session" );
});

test("S4: an inactive card (isActive false or absent) shows a hollow ○ titled Inactive session", () => {
  for (const opts of [ { appTimezone: "UTC", isActive: false }, { appTimezone: "UTC" } ]) {
    const card = renderSenderCard(makeSender(), [], opts);
    assert.ok( !card.classList.contains("sender-card-active") );
    const dot = card.querySelector(".sender-active-indicator")!;
    assert.equal( dot.textContent, "○" );
    assert.equal( dot.getAttribute("title"), "Inactive session" );
  }
});

// ---------------------------------------------------------------------------
// F5 lane (Cheech 2026-06-22) — inline voice-input row (MATCH-LEGACY rebuild).
// CC sessions emit `.cc-voice-input` > `.cc-voice-input-row` (conv-mode + mic +
// input + send) BETWEEN the header and `.sender-card-dates`; non-CC omit it.
// The static structure is what the component-isolation parity harness sees, so
// the Tier-3 voice-region carve can lift. SenderCardRecorderRenderer adds only
// behavior on top.
// ---------------------------------------------------------------------------

test("senderCard: CC session emits the inline voice-input row with all four legacy controls", () => {
  const card = renderSenderCard(
    makeSender({ sender_id: "claude.code@lupin.deepily.ai#parity01" }),
    [],
    { appTimezone: "UTC" },
  );
  const vi = card.querySelector(".cc-voice-input");
  assert.notEqual(vi, null, ".cc-voice-input present for a CC session");
  assert.equal(vi!.getAttribute("data-session-hash"), "parity01");
  assert.equal(vi!.getAttribute("data-sender-id"), "claude.code@lupin.deepily.ai#parity01");
  const row = vi!.querySelector(".cc-voice-input-row");
  assert.notEqual(row, null, ".cc-voice-input-row present");
  // The four legacy-verbatim controls.
  assert.ok( row!.querySelector(".sender-conversation-mode-btn") !== null, "conv-mode toggle present" );
  assert.ok( row!.querySelector(".stt-button.cc-session-stt") !== null, "mic present" );
  const msgInput = row!.querySelector("input.cc-session-msg-input") as HTMLInputElement | null;
  assert.notEqual(msgInput, null, "text input present");
  assert.equal(msgInput!.getAttribute("id"), "cc-session-input-parity01", "input id composed with the session hash");
  assert.equal(msgInput!.getAttribute("placeholder"), "Send voice/text to CC session...");
  assert.ok( row!.querySelector(".response-submit-button.cc-session-send") !== null, "send present" );
  // Mux idiom: NO inline onclick anywhere in the row.
  assert.ok( vi!.querySelector("[onclick]") === null, "no inline onclick (mux idiom)" );
});

test("senderCard: voice-input row sits BETWEEN the header and the dates region (legacy position)", () => {
  const card = renderSenderCard(
    makeSender({ sender_id: "claude.code@lupin.deepily.ai#parity01" }),
    [],
    { appTimezone: "UTC" },
  );
  const kids = [ ...card.children ].map(el => el.className);
  const headerIdx = kids.findIndex(c => c.includes("sender-card-header"));
  const voiceIdx  = kids.findIndex(c => c.includes("cc-voice-input"));
  const datesIdx  = kids.findIndex(c => c.includes("sender-card-dates"));
  assert.ok(headerIdx >= 0 && voiceIdx >= 0 && datesIdx >= 0, "all three regions present");
  assert.ok(headerIdx < voiceIdx && voiceIdx < datesIdx,
    `expected header < voice-input < dates; got ${headerIdx}/${voiceIdx}/${datesIdx}`);
});

test("senderCard: conversation_mode_active=true marks the toggle is-active with the 🔊 glyph", () => {
  const card = renderSenderCard(
    makeSender({ sender_id: "claude.code@lupin.deepily.ai#parity01", conversation_mode_active: true }),
    [],
    { appTimezone: "UTC" },
  );
  const btn = card.querySelector(".sender-conversation-mode-btn")!;
  assert.ok(btn.classList.contains("is-active"), "is-active when conversation mode is on");
  assert.equal(btn.textContent, "🔊");
  assert.equal(btn.getAttribute("data-session-id"), "parity01");
});

test("senderCard: conversation_mode_active=false omits is-active and uses the 🤭 glyph", () => {
  const card = renderSenderCard(
    makeSender({ sender_id: "claude.code@lupin.deepily.ai#parity01", conversation_mode_active: false }),
    [],
    { appTimezone: "UTC" },
  );
  const btn = card.querySelector(".sender-conversation-mode-btn")!;
  assert.ok(!btn.classList.contains("is-active"), "no is-active when conversation mode is off");
  assert.equal(btn.textContent, "🤭");
});

// ---------------------------------------------------------------------------
// A-2 #4 — the SOLO icon set. Legacy carries two and switches on the interaction
// mode (notifications.js:19192-19203); this page hardcoded the chorus pair.
//
// 🔴 THE TWO SETS DESCRIBE DIFFERENT THINGS, which is why the wrong one is worse
// than a cosmetic slip. In chorus the button asks "does this session speak aloud?"
// In solo it asks "does this session HOLD the line?" — a monopoly other sessions
// wait behind. A solo host was shown speakerphone iconography and a tooltip about
// going quiet, for a click whose actual effect was to claim or release the monopoly.
//
// Both sets are permanent (Rick, 2026-05-12: parallel preservation, not a flag with
// a sunset), so neither is a migration state.
// ---------------------------------------------------------------------------

const CC_SENDER = "claude.code@lupin.deepily.ai#parity01";

test("senderCard SOLO: conversation mode ON uses 📞 and the MONOPOLY tooltip (A-2 #4)", () => {
  const card = renderSenderCard(
    makeSender({ sender_id: CC_SENDER, conversation_mode_active: true }),
    [], { appTimezone: "UTC", ttsInteractionMode: "solo" },
  );
  const btn = card.querySelector(".sender-conversation-mode-btn")!;
  assert.equal(btn.textContent, "📞");
  assert.ok(btn.classList.contains("is-active"));
  assert.equal(btn.getAttribute("title"),
    "Conversation mode ON — this session monopolizes TTS (click to release)");
});

test("senderCard SOLO: conversation mode OFF uses 🔔 and the CLAIM tooltip (A-2 #4)", () => {
  const card = renderSenderCard(
    makeSender({ sender_id: CC_SENDER, conversation_mode_active: false }),
    [], { appTimezone: "UTC", ttsInteractionMode: "solo" },
  );
  const btn = card.querySelector(".sender-conversation-mode-btn")!;
  assert.equal(btn.textContent, "🔔");
  assert.ok(!btn.classList.contains("is-active"));
  assert.equal(btn.getAttribute("title"), "Notification mode — no monopoly (click to claim TTS)");
});

test("senderCard CHORUS: the explicit mode keeps the 🔊/🤭 pair — the branch did not invert", () => {
  // Passing "chorus" explicitly must land where omitting it lands. Without this, a
  // reversed ternary would still pass both solo tests and both legacy tests above,
  // because those omit the option and take the default path.
  const on = renderSenderCard(
    makeSender({ sender_id: CC_SENDER, conversation_mode_active: true }),
    [], { appTimezone: "UTC", ttsInteractionMode: "chorus" },
  );
  const off = renderSenderCard(
    makeSender({ sender_id: CC_SENDER, conversation_mode_active: false }),
    [], { appTimezone: "UTC", ttsInteractionMode: "chorus" },
  );
  assert.equal(on.querySelector(".sender-conversation-mode-btn")!.textContent, "🔊");
  assert.equal(off.querySelector(".sender-conversation-mode-btn")!.textContent, "🤭");
});

test("senderCard: an ABSENT mode paints chorus — legacy's `|| 'chorus'` fallback (A-2 #4)", () => {
  // What the page shows before /api/config/client answers. It must not be solo:
  // painting monopoly iconography first would claim a setting nobody has read.
  const card = renderSenderCard(
    makeSender({ sender_id: CC_SENDER, conversation_mode_active: true }),
    [], { appTimezone: "UTC" },
  );
  assert.equal(card.querySelector(".sender-conversation-mode-btn")!.textContent, "🔊");
});

test("senderCard: non-CC sender (no '#') omits the voice-input row entirely (legacy parity)", () => {
  const card = renderSenderCard(
    makeSender({ sender_id: "lupin-arbiter-app-8001" }),
    [],
    { appTimezone: "UTC" },
  );
  assert.ok( card.querySelector(".cc-voice-input") === null, "no voice row for a non-CC sender" );
  assert.ok( card.querySelector(".cc-voice-input-row") === null );
});

test("senderCard: injected opts.now drives the status glyph deterministically", () => {
  const ts  = Date.UTC(2026, 4, 5, 14, 0);
  // now == 30 min after last activity → active (🟢).
  const card = renderSenderCard(makeSender({ last_active_ts: ts }), [], { appTimezone: "UTC", now: ts + 30 * 60_000 });
  assert.equal(card.querySelector(".sender-status")!.textContent, "🟢");
});

// senderStatusGlyph — direct coverage of every recency branch.
test("senderStatusGlyph: no activity (<=0) → ⚪", () => {
  assert.equal(senderStatusGlyph(0, 1_000), "⚪");
  assert.equal(senderStatusGlyph(-5, 1_000), "⚪");
});

test("senderStatusGlyph: within the last hour → 🟢", () => {
  const ts = 10_000_000;
  assert.equal(senderStatusGlyph(ts, ts + 59 * 60_000), "🟢");
});

test("senderStatusGlyph: within the last day → 🟡", () => {
  const ts = 10_000_000;
  assert.equal(senderStatusGlyph(ts, ts + 5 * 3_600_000), "🟡");
});

test("senderStatusGlyph: older than a day → ⚪", () => {
  const ts = 10_000_000;
  assert.equal(senderStatusGlyph(ts, ts + 48 * 3_600_000), "⚪");
});

// ---------------------------------------------------------------------------
// CSS-parity 2026-06-17: --persona-color-rgb is set alongside --persona-color
// so the header gradient, card box-shadow ring, and .sender-message.incoming
// gradient pick up the persona tint instead of the neutral fallback.
// ---------------------------------------------------------------------------

test("senderCard: valid persona color sets --persona-color-rgb triplet", () => {
  const card = renderSenderCard(
    makeSender({ voice_persona: makePersona({ color: "#ab1234" }) }),
    [],
    { appTimezone: "UTC" },
  );
  assert.equal(card.style.getPropertyValue("--persona-color"), "#ab1234");
  assert.equal(card.style.getPropertyValue("--persona-color-rgb"), "171, 18, 52");
});

test("senderCard: unparseable persona color skips --persona-color-rgb (hex var still set)", () => {
  const card = renderSenderCard(
    makeSender({ voice_persona: makePersona({ color: "tomato" }) }),
    [],
    { appTimezone: "UTC" },
  );
  // --persona-color still carries the raw value; the rgb triplet is omitted so
  // the stylesheet falls back to its neutral default.
  assert.equal(card.style.getPropertyValue("--persona-color"), "tomato");
  assert.equal(card.style.getPropertyValue("--persona-color-rgb"), "");
});

// hexToRgbTriplet — direct unit coverage of every branch.
test("hexToRgbTriplet: 6-digit hex with leading #", () => {
  assert.equal(hexToRgbTriplet("#FFD600"), "255, 214, 0");
});

test("hexToRgbTriplet: 6-digit hex without leading # (trimmed)", () => {
  assert.equal(hexToRgbTriplet("  00ff80 "), "0, 255, 128");
});

test("hexToRgbTriplet: 3-digit shorthand expands to full channels", () => {
  assert.equal(hexToRgbTriplet("#0f8"), "0, 255, 136");
});

test("hexToRgbTriplet: wrong-length input returns null", () => {
  assert.equal(hexToRgbTriplet("#abcd"), null);
});

test("hexToRgbTriplet: non-hex characters return null", () => {
  assert.equal(hexToRgbTriplet("#gggggg"), null);
});

// ---------------------------------------------------------------------------
// Bug#1 — progress-group head election (self-contained block; composes with
// any L3/V10 header-render cases). Fix lives in renderSenderCard's grouping
// body: elect ONE head per progress_group_id + pre-filter non-heads, so the
// group renders exactly one `.progress-group-head` instead of one-per-member.
// ---------------------------------------------------------------------------

describe("Bug#1 — progress-group head election (176× → 1×)", () => {
  const pgNotif = (id: string, ts: number, gid: string): Notification => ({
    ...makeNotification(id, ts),
    progress_group_id: gid,
  });

  test("elects exactly ONE head per group + pre-filters non-heads; non-progress row kept", () => {
    // A single group `g1` whose 5 members exercise every election branch:
    //   m: first-seen (cur === undefined)        → head = m
    //   a: tie ts, "a" < "m"  (id_hash lower)     → head = a
    //   z: tie ts, "z" < "a"  false               → keep a
    //   q: ts 50 < 100        (earlier arrives)   → head = q  ← elected (earliest)
    //   b: ts 200, not earlier, not tie           → keep q
    // Plus one non-progress row (no group) that must survive the pre-filter.
    const notifs: Notification[] = [
      pgNotif("m", 100, "g1"),
      pgNotif("a", 100, "g1"),
      pgNotif("z", 100, "g1"),
      pgNotif("q",  50, "g1"),
      pgNotif("b", 200, "g1"),
      makeNotification("np", 100),
    ];
    const card = renderSenderCard(makeSender(), notifs, { appTimezone: "UTC" });

    // Exactly ONE head across the whole card (pre-fix: one per member).
    assert.equal(card.querySelectorAll(".progress-group-head").length, 1);
    // The elected head is the earliest-ts member (q).
    const headMsg = card.querySelector(".progress-group-head")?.closest(".sender-message");
    assert.equal(headMsg?.getAttribute("data-id-hash"), "q");
    // Non-head group members are pre-filtered → NOT rendered as flat rows.
    for (const gone of ["m", "a", "z", "b"]) {
      assert.ok( card.querySelector(`.sender-message[data-id-hash="${gone}"]`) === null );
    }
    // The non-progress row survives and renders flat (no head wrapper).
    const np = card.querySelector('.sender-message[data-id-hash="np"]');
    assert.ok(np, "non-progress row should render");
    assert.ok( np!.querySelector(".progress-group-head") === null );
  });

  test("cross-date-span group elects exactly ONE head (not one-per-date)", () => {
    // Two members of the SAME group on DIFFERENT calendar dates. Pre-fix, each
    // date accordion renders its own head → 2 heads. Electing on the full list
    // BEFORE date-grouping yields exactly ONE head (the earlier-ts member),
    // guarding the cross-date multi-head hazard.
    const day1 = Date.UTC(2026, 4, 5, 10, 0);   // 2026-05-05
    const day2 = Date.UTC(2026, 4, 6, 10, 0);   // 2026-05-06
    const card = renderSenderCard(makeSender(), [
      pgNotif("d2", day2, "gx"),   // list order deliberately newest-first
      pgNotif("d1", day1, "gx"),
    ], { appTimezone: "UTC" });

    assert.equal(card.querySelectorAll(".progress-group-head").length, 1);
    const headMsg = card.querySelector(".progress-group-head")?.closest(".sender-message");
    assert.equal(headMsg?.getAttribute("data-id-hash"), "d1");   // earliest ts, regardless of list order
  });

  // C3 (2026-09-10) — a day's count is every row of that day, like the card's
  // header and like legacy's dateGroup.length, not only the rows left after the
  // collapse above. Measured before the fix: a day read (30) under a header of (489).
  test("C3: the date count includes collapsed progress members, matching the card header", () => {
    const card = renderSenderCard(makeSender(), [
      pgNotif("p1", 100, "g1"),
      pgNotif("p2", 200, "g1"),
      pgNotif("p3", 300, "g1"),
      makeNotification("np", 150),
    ], { appTimezone: "UTC" });
    assert.equal(card.querySelector(".sender-message-count")!.textContent, "(4)");
    assert.equal(card.querySelector(".date-count")!.textContent, "(4)", "the day counts the same rows as the header");
    assert.equal(card.querySelectorAll(".sender-message").length, 2, "but renders only the head and the plain row");
  });

  test("C3: each day counts its own rows when a progress group spans two dates", () => {
    const day1 = Date.UTC(2026, 4, 5, 10, 0);   // 2026-05-05
    const day2 = Date.UTC(2026, 4, 6, 10, 0);   // 2026-05-06
    const card = renderSenderCard(makeSender(), [
      pgNotif("d1",  day1, "gx"),               // the elected head, on day 1
      pgNotif("d2a", day2, "gx"),               // collapsed, but still a day-2 row
      makeNotification("n2", day2 + 60_000),
    ], { appTimezone: "UTC" });
    const counts = Array.from(card.querySelectorAll(".date-accordion")).map(
      a => `${a.getAttribute("data-date-key")}:${a.querySelector(".date-count")!.textContent}`,
    );
    assert.deepEqual(counts, ["2026-05-06:(2)", "2026-05-05:(1)"]);
  });
});

// R5 — session name/topic rendered into .sender-session-name (CC sessions only).
test("R5: a CC session's session_name renders into .sender-session-name", () => {
  const card = renderSenderCard(
    makeSender({ sender_id: "claude.code@lupin.deepily.ai#a1b2c3d4", session_name: "Deploy pipeline" }),
    [], { appTimezone: "UTC" },
  );
  assert.equal(card.querySelector(".sender-session-name")!.textContent, "Deploy pipeline");
});

test("R5: a CC session without a session_name renders an empty .sender-session-name", () => {
  const card = renderSenderCard(
    makeSender({ sender_id: "claude.code@lupin.deepily.ai#b2c3d4e5" }),
    [], { appTimezone: "UTC" },
  );
  assert.equal(card.querySelector(".sender-session-name")!.textContent, "");
});

// ===========================================================================
// Row 8105670f — the null-vs-undefined persona predicate, senderCard sites.
//
// CONTRACT TESTS, NOT BUG REPRODUCTIONS. `SenderRecord.voice_persona` is typed
// `?: VoicePersona` — optional, never NULLABLE — and every production writer of
// that field normalises at the boundary (SenderStore.ts:229/:395 both sit behind
// a truthiness guard, :387 `delete`s, NotificationsListRenderer.stubSender omits
// the field). So a `null` CANNOT reach renderSenderCard at HEAD, and these two
// cases cast one past the type deliberately. They exist because row 275e5c57
// proved the identical predicate wrong one file over, where the null COULD
// arrive — the guard is corrected here so the trap is not armed for the next
// writer who adds a path into this field.
//
// Both sites live inside one renderSenderCard() call, so either one alone
// reverting to `!== undefined` reddens BOTH cases. Per-site discrimination is
// the mutation arm, not the assertion.
// ===========================================================================

test("senderCard: a NULL voice_persona sets no --persona-color (row 8105670f, site 1)", () => {
  const sender = makeSender({ voice_persona: null as unknown as VoicePersona });
  const card   = renderSenderCard(sender, [], { appTimezone: "UTC" });
  assert.equal(card.style.getPropertyValue("--persona-color"), "");
  assert.equal(card.style.getPropertyValue("--persona-color-rgb"), "");
});

test("senderCard: a NULL voice_persona builds no badge either (row 8105670f, site 2)", () => {
  const sender = makeSender({ voice_persona: null as unknown as VoicePersona });
  const card   = renderSenderCard(sender, [], { appTimezone: "UTC" });
  assert.equal(card.querySelectorAll(".sender-persona-badge").length, 0);
});
