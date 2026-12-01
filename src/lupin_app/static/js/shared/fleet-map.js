/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line, same as approve-link.js.
/**
 * The fleet map overlay, shared by both clients.
 *
 * A globe button on the focus bar opens one large overlay over the page. It shows every live seat, who it
 * reports to, what it says it is doing, and what waits on the operator.
 *
 * It draws only what the server sends. Every age and every sentence arrives already formatted. Facts come
 * from records, and anything a seat wrote itself is labelled "self-reported".
 *
 * Plain JS, because notifications.js is a classic script with no build step. It reads this through
 * `window.LUPIN_FLEET_MAP`. The multiplexer imports the same file.
 * The client passes in what differs: how a request is sent, and the approve-link library with its sender.
 */

/** Reads the last known snapshot. */
export const FLEET_MAP_PATH = "/api/fleet/map";
/** The stored reports alone, read when the map route is not served yet. */
export const FLEET_REPORTS_PATH = "/api/fleet/reports";
/** Asks the seats whose report is old, and answers with the snapshot at once. */
export const FLEET_MAP_REFRESH_PATH = "/api/fleet/refresh";
/** The websocket event carrying one seat's card as its answer arrives. */
export const FLEET_MAP_EVENT = "fleet_report_update";
const MESSAGE_PATH = "/api/notify";
/** The prefilled text of the message pop-up. */
export const DEFAULT_MESSAGE = "Want to walk me through your blockers?";

/** @type {Record<string, string>} */
const WORK_STATE_TEXT = {
  working         : "● working",
  waiting_on_user : "◐ waiting",
  waiting_on_manager : "◐ waiting on its manager",
  waiting_on_peer : "◐ waiting on a peer",
  blocked_on_task : "⛔ blocked on a task",
  idle            : "○ idle",
};

// The server gives a seat 90 seconds to answer; a little longer, so its own read has expired the ask.
const REPLY_WAIT_MS = 95_000;

const REPORTS_ONLY_NOTE = "Reports only: live facts, ages and waiting on you are not served yet. A listed seat may have ended.";

// The two link shapes shared/approve-link.js claims.
const VIEW_PREFIX    = "/app/tasks/view?row=";
const APPROVE_PREFIX = "/app/tasks/approve?row=";

/**
 * The seats in tree order: each root followed by everyone who reports to it.
 *
 * Requires: `seats` is an array, or anything else for none.
 * Ensures:
 *     - every seat appears exactly once, as `{ seat, depth }`
 *     - a seat whose manager is not in the list, or is itself, is a root
 *     - seats that report to each other in a ring are still listed, as roots
 *     - the server's order is kept among siblings
 *
 * @param {unknown} seats
 * @returns {Array<{ seat: any, depth: number }>}
 */
export function orderSeats( seats ) {
  const list    = Array.isArray( seats ) ? seats : [];
  const known   = new Set( list.map( ( s ) => s.session_id ) );
  const reports = new Map();
  const roots   = [];
  for ( const seat of list ) {
    const manager = seat.manager_session_id;
    if ( manager && manager !== seat.session_id && known.has( manager ) ) {
      if ( !reports.has( manager ) ) reports.set( manager, [] );
      reports.get( manager ).push( seat );
    } else {
      roots.push( seat );
    }
  }
  /** @type {Array<{ seat: any, depth: number }>} */
  const out  = [];
  const seen = new Set();
  const walk = ( /** @type {any} */ seat, /** @type {number} */ depth ) => {
    if ( seen.has( seat ) ) return;
    seen.add( seat );
    out.push( { seat, depth } );
    for ( const child of reports.get( seat.session_id ) || [] ) walk( child, depth + 1 );
  };
  for ( const root of roots ) walk( root, 0 );
  for ( const seat of list ) walk( seat, 0 );
  return out;
}

/**
 * The snapshot with one pushed update folded in.
 *
 * Ensures:
 *     - the pushed seat replaces the one with its session id, or is added at the end
 *     - a pushed refresh block replaces the old one
 *     - the given snapshot is not changed
 *
 * @param {any} snapshot
 * @param {any} update  `{ seat?, refresh? }`
 * @returns {any}
 */
export function applySeatUpdate( snapshot, update ) {
  const next = { ...snapshot, seats : [ ...( snapshot.seats || [] ) ] };
  const seat = update ? update.seat : null;
  if ( seat && seat.session_id ) {
    const at = next.seats.findIndex( ( /** @type {any} */ s ) => s.session_id === seat.session_id );
    if ( at < 0 ) next.seats.push( seat );
    else next.seats[ at ] = seat;
  }
  if ( update && update.refresh ) next.refresh = update.refresh;
  return next;
}

/**
 * A snapshot made from the stored reports alone, for a server that has no map route yet.
 *
 * Ensures:
 *     - one seat per report, in the server's order, carrying only what the seat said
 *     - no age, estimate, manager or waiting-on-you: those are facts or server formatting
 *     - a report whose identity the server could not verify says so in `identity_text`
 *     - null when the body has no `reports` list
 *
 * @param {any} body  `{ reports: [ { session_id, persona, project, as_of, identity_verified, report } ] }`
 * @returns {any}
 */
export function snapshotFromReports( body ) {
  if ( !body || !Array.isArray( body.reports ) ) return null;
  const seats = body.reports.map( ( /** @type {any} */ stored ) => {
    const report = stored.report;
    return {
      session_id    : stored.session_id,
      persona       : stored.persona,
      project       : stored.project,
      as_of         : stored.as_of,
      work_state    : report.work_state,
      headline      : report.headline,
      now           : report.now ? { summary : report.now.summary, row : report.now.row } : null,
      just_finished : report.just_finished,
      up_next       : report.up_next,
      blocked_on    : report.blocked_on,
      depends_on    : report.depends_on,
      identity_text : stored.identity_verified === false ? "identity not yet confirmed" : null,
    };
  } );
  return { reports_only : true, seats };
}

/**
 * The header's line about the refresh and the count of seats waiting on the operator.
 *
 * Ensures:
 *     - `refreshing` is true only while the server says a refresh runs and the operator has not stopped it
 *     - `waiting` counts the seats marked `waiting_on_user` or listing a question not yet expired,
 *       so every card that draws 🙋 is counted
 *
 * @param {any} snapshot
 * @param {boolean} stopped
 * @returns {{ refreshing: boolean, text: string, waiting: number }}
 */
export function headerState( snapshot, stopped ) {
  const refresh    = ( snapshot && snapshot.refresh ) || {};
  const seats      = ( snapshot && snapshot.seats ) || [];
  const refreshing = Boolean( refresh.in_progress ) && !stopped;
  const counted    = `${refresh.answered || 0} of ${refresh.asked || 0} seats answered`;
  let text = "";
  if ( refreshing ) text = `Refreshing… ${counted}`;
  else if ( refresh.asked ) text = stopped && refresh.in_progress ? `Stopped. ${counted}` : counted;
  const waits = ( /** @type {any} */ s ) => s.waiting_on_user || ( s.questions || [] ).some( ( /** @type {any} */ q ) => !q.expired );
  return { refreshing, text, waiting : seats.filter( waits ).length };
}

/**
 * Whether the server marks this seat as a manager.
 *
 * Ensures: true only for `manager_figure` true; who reports to whom is not read.
 *
 * @param {any} seat
 * @returns {boolean}
 */
export function isManager( seat ) {
  return seat.manager_figure === true;
}

/**
 * The one key a seat's messages are sent and filed under.
 *
 * Requires:
 *     - `seat.session_id` is set
 *
 * Ensures:
 *     - returns the server's `message_job_id`, or the first 8 characters of the session id without one
 *
 * @param {any} seat
 * @returns {string}
 */
function messageJobId( seat ) {
  return seat.message_job_id || seat.session_id.slice( 0, 8 );
}

/**
 * The request path that sends one typed message to a seat's session.
 *
 * Requires:
 *     - `seat.project` names the seat's project
 *     - `from` is the signed-in operator's email
 *
 * Ensures:
 *     - the message is addressed by the server's `message_job_id`, the id the seat's listener keeps
 *       across a clear, or by the first 8 characters of the session id when the server sent none
 *
 * @param {any} seat
 * @param {string} text
 * @param {string} from
 * @returns {string}
 */
export function messagePath( seat, text, from ) {
  const params = new URLSearchParams( {
    message     : text,
    type        : "user_initiated_message",
    direction   : "human_to_ai",
    priority    : "medium",
    target_user : `claude.code@${seat.project}.deepily.ai`,
    sender_id   : from,
    job_id      : messageJobId( seat ),
  } );
  return `${MESSAGE_PATH}?${params.toString()}`;
}

/**
 * The sender id a seat's history card is filed under.
 *
 * Requires:
 *     - `seat.project` and `seat.session_id` are set
 *
 * Ensures:
 *     - returns one id, `claude.code@<project>.deepily.ai#<job id the message is sent with>`
 *     - a history load files the stored message under this same id
 *
 * @param {any} seat
 * @returns {string[]}
 */
export function seatSenderIds( seat ) {
  return [ `claude.code@${seat.project}.deepily.ai#${messageJobId( seat )}` ];
}

/**
 * Pins a pop-up where drawn, makes that size its smallest, and lets its header drag it.
 *
 * Requires:
 *     - `root` is in the document and holds one `header`
 *
 * Ensures:
 *     - the pop-up is fixed to the window at the place it was drawn, and can be made as large as the window
 *     - its width and height at this moment are its minimum
 *     - a left-button drag on the header, but not on a button in it, moves it and keeps it inside the window
 *     - the returned function ends a drag still in progress
 *
 * @param {Document} doc
 * @param {HTMLElement} root
 * @returns {() => void}
 */
function floatPopup( doc, root ) {
  const drawn = root.getBoundingClientRect();
  Object.assign( root.style, {
    position  : "fixed",
    transform : "none",
    left      : `${drawn.left}px`,
    top       : `${drawn.top}px`,
    // A width in percent would be read against the window once fixed, so the drawn width is kept.
    width     : `${drawn.width}px`,
    minWidth  : `${drawn.width}px`,
    minHeight : `${drawn.height}px`,
    maxWidth  : "100vw",
    maxHeight : "100vh",
  } );
  const header = /** @type {HTMLElement} */ ( root.querySelector( "header" ) );
  let grab = /** @type {{ x: number, y: number } | null} */ ( null );

  // A pop-up wider or taller than the window may sit left of or above it, so every part stays reachable.
  const within = ( /** @type {number} */ at, /** @type {number} */ spare ) => Math.min( Math.max( at, Math.min( 0, spare ) ), Math.max( 0, spare ) );
  const move = ( /** @type {any} */ ev ) => {
    const view = /** @type {Window} */ ( doc.defaultView );
    const size = root.getBoundingClientRect();
    const at   = /** @type {{ x: number, y: number }} */ ( grab );
    root.style.left = `${within( ev.clientX - at.x, view.innerWidth - size.width )}px`;
    root.style.top  = `${within( ev.clientY - at.y, view.innerHeight - size.height )}px`;
  };
  const drop = () => {
    grab = null;
    doc.removeEventListener( "pointermove", move );
    doc.removeEventListener( "pointerup", drop );
    doc.removeEventListener( "pointercancel", drop );
  };
  header.addEventListener( "pointerdown", ( /** @type {any} */ ev ) => {
    if ( ev.button !== 0 || ev.target.closest( "button" ) ) return;
    ev.preventDefault();   // no text selection while dragging
    const box = root.getBoundingClientRect();
    grab = { x : ev.clientX - box.left, y : ev.clientY - box.top };
    doc.addEventListener( "pointermove", move );
    doc.addEventListener( "pointerup", drop );
    doc.addEventListener( "pointercancel", drop );
  } );
  return drop;
}

/**
 * One element, with its attributes and children. Text always goes in as text, never as HTML.
 *
 * @param {Document} doc
 * @param {string} tag
 * @param {Record<string, unknown>} attrs
 * @param {...(Node | string | null | undefined)} children
 * @returns {HTMLElement}
 */
function el( doc, tag, attrs, ...children ) {
  const node = doc.createElement( tag );
  for ( const [ name, value ] of Object.entries( attrs ) ) {
    if ( value === null || value === undefined || value === false ) continue;
    node.setAttribute( name, value === true ? "" : String( value ) );
  }
  for ( const child of children ) {
    if ( child === null || child === undefined || child === "" ) continue;
    node.append( child );
  }
  return node;
}

/**
 * The refresh state of one card, or "" when there is nothing to say.
 *
 * @param {any} seat
 * @param {boolean} stopped
 * @returns {string}
 */
function cardRefreshText( seat, stopped ) {
  if ( seat.refresh_state === "asking" ) return stopped ? "" : "⟳ asking…";
  if ( seat.refresh_state === "answered" ) return `✓ ${seat.refresh_text || "answered"}`;
  if ( seat.refresh_state === "no_reply" ) return `✗ ${seat.refresh_text || "no reply"}`;
  return "";
}

/**
 * A link to one task row, handled by the approve-link library's view click.
 *
 * @param {Document} doc
 * @param {string} rowId
 * @returns {HTMLElement}
 */
function rowLink( doc, rowId ) {
  return el( doc, "a", { href : VIEW_PREFIX + rowId, class : "fleet-map-row-link", title : rowId }, `row ${rowId.slice( 0, 8 )} 📋` );
}

/**
 * A titled block of the drawer, or null when it has no lines.
 *
 * @param {Document} doc
 * @param {string} title
 * @param {Array<any[] | null>} lines  null entries are dropped
 * @returns {HTMLElement | null}
 */
function block( doc, title, lines ) {
  const kept = /** @type {any[][]} */ ( lines.filter( Boolean ) );
  if ( kept.length === 0 ) return null;
  return el( doc, "section", { class : "fleet-map-block" },
    el( doc, "h4", {}, title ),
    el( doc, "ul", {}, ...kept.map( ( parts ) => el( doc, "li", {}, ...parts ) ) ) );
}

/**
 * One reported work item: its words, its server-formatted extras, and its row link.
 *
 * @param {Document} doc
 * @param {any} item
 * @param {(rowId: string | null | undefined) => Array<Node | string>} mark  the 🙋 of a waiting row
 * @returns {any[]}
 */
function itemParts( doc, item, mark ) {
  const extras = [ item.age, item.estimate_text ].filter( Boolean ).join( " · " );
  return [ ...mark( item.row ), item.summary, extras ? ` (${extras})` : "", item.row ? " " : "", item.row ? rowLink( doc, item.row ) : null ];
}

/**
 * The lane: segments sized by the server's minutes, then the words a phone can read.
 *
 * @param {Document} doc
 * @param {any[]} segments
 * @returns {HTMLElement}
 */
function timelineLane( doc, segments ) {
  const lane = el( doc, "div", { class : "fleet-map-timeline", "data-testid" : "fleet-map-timeline" } );
  const key  = el( doc, "ul", { class : "fleet-map-timeline-key" } );
  for ( const segment of segments ) {
    const words = `${segment.label}: ${segment.text}`;
    const bar   = el( doc, "span", { class : "fleet-map-segment", "data-kind" : segment.kind, title : words } );
    bar.style.flexGrow = String( Math.max( segment.minutes || 0, 1 ) );
    lane.append( bar );
    key.append( el( doc, "li", { "data-kind" : segment.kind }, words ) );
  }
  return el( doc, "section", { class : "fleet-map-block" }, el( doc, "h4", {}, "Timeline" ), lane, key );
}

/**
 * What to say about a question that has no answer link.
 *
 * @param {string | null | undefined} source  "notification", "hold", "operator_block" or "report_claim"; anything else claims nothing
 * @returns {string}
 */
function whereText( source ) {
  if ( source === "notification" ) return "answer it in its notification card";
  if ( source === "hold" || source === "operator_block" || source === "report_claim" ) return "no card to click: send a message or change the row";
  return "no answer link";
}

/**
 * The 🙋 of one waiting topic. With `canMessage` it is the button that opens the pop-up.
 *
 * @param {Document} doc
 * @param {any} seat
 * @param {number} index  the topic's place in `seat.questions`
 * @param {boolean} canMessage
 * @returns {HTMLElement}
 */
function topicMark( doc, seat, index, canMessage ) {
  if ( !canMessage ) return el( doc, "span", { class : "fleet-map-topic-mark", "data-testid" : "fleet-map-topic-mark" }, "🙋" );
  return el( doc, "button", { type : "button", class : "fleet-map-ask", "data-testid" : "fleet-map-message-btn",
    "data-session-id" : seat.session_id, "data-topic" : index, "aria-label" : `Message ${seat.persona}`,
    title : `Message ${seat.persona} about this` }, "🙋" );
}

/**
 * One question: what the operator is asked, and how to answer.
 *
 * The words are the server's `ask`; an expired question has none and shows its own text.
 * The approve link is the server's `answer_link`, which it sends only for a row still held.
 * On any other row the approve-link module would redraw it as "approved ✅".
 * With no link the line follows the server's `source`.
 * A notification question is answered in its card. Nothing else has a card.
 * Without a `source`, only the missing link is stated.
 *
 * @param {Document} doc
 * @param {any} question
 * @returns {any[]}
 */
function questionParts( doc, question ) {
  const parts = [ question.expired ? "expired question: " : "", question.ask || question.text ];
  const link = question.answer_link;
  if ( link && link.startsWith( APPROVE_PREFIX ) ) parts.push( " ", el( doc, "a", { href : link }, "approve ☐" ) );
  else parts.push( " ", el( doc, "span", { class : "fleet-map-answer-where" }, whereText( question.source ) ) );
  return parts;
}

/**
 * The card's list of the topics that wait on the operator, or null when none does.
 *
 * @param {Document} doc
 * @param {any} seat
 * @param {boolean} canMessage
 * @returns {HTMLElement | null}
 */
function topicList( doc, seat, canMessage ) {
  const open = ( seat.questions || [] ).map( ( /** @type {any} */ q, /** @type {number} */ index ) => ( { q, index } ) )
    .filter( ( /** @type {any} */ t ) => !t.q.expired );
  if ( open.length === 0 ) return null;
  return el( doc, "ul", { class : "fleet-map-topics", "data-testid" : "fleet-map-topics" },
    ...open.map( ( /** @type {any} */ { q, index } ) => el( doc, "li", { class : "fleet-map-topic", "data-testid" : "fleet-map-topic", "data-source" : q.source },
      topicMark( doc, seat, index, canMessage ), " ", ...questionParts( doc, q ) ) ) );
}

/**
 * The drawer's body for one seat.
 *
 * @param {Document} doc
 * @param {any} seat
 * @param {any[]} seats
 * @param {boolean} reportsOnly  true when no facts are served, so none are drawn
 * @param {boolean} canMessage  true to make each waiting topic's 🙋 a message button
 * @returns {Array<HTMLElement | null>}
 */
function drawerBody( doc, seat, seats, reportsOnly, canMessage ) {
  const manager = seats.find( ( s ) => s.session_id === seat.manager_session_id );
  const facts   = reportsOnly ? [] : [
    [ manager ? `reports to ${manager.persona}` : "reports to no one on record" ],
    [ seat.spawned_text || "spawn time unknown" ],
    seat.liveness ? [ `liveness: ${seat.liveness}` ] : null,
    seat.project ? [ `project: ${seat.project}` ] : null,
  ];
  const claims = [
    seat.headline ? [ seat.headline ] : [ seat.no_report_text || "no report" ],
    seat.report_age ? [ `report ${seat.report_age}` ] : null,
    seat.identity_text ? [ seat.identity_text ] : null,
    reportsOnly ? [ `reported at ${seat.as_of}` ] : null,
  ];
  const asked     = seat.questions || [];
  const questions = asked.map( ( /** @type {any} */ q, /** @type {number} */ index ) => [
    ...( q.expired ? [] : [ topicMark( doc, seat, index, canMessage ), " " ] ),
    ...questionParts( doc, q ),
    ...( q.row ? [ " ", rowLink( doc, q.row ) ] : [] ),
  ] );
  const waitingRows = new Set( asked.filter( ( /** @type {any} */ q ) => !q.expired && q.row ).map( ( /** @type {any} */ q ) => q.row ) );
  const mark = ( /** @type {string | null | undefined} */ rowId ) => waitingRows.has( rowId )
    ? [ el( doc, "span", { class : "fleet-map-topic-mark", "data-testid" : "fleet-map-topic-mark", title : "waiting on you" }, "🙋" ), " " ] : [];
  const timeline  = seat.timeline || [];
  return [
    block( doc, "Waiting on you", questions ),
    block( doc, "Check these", [ ...( seat.flags || [] ).map( ( /** @type {any} */ f ) => [ `⚠ ${f.text}` ] ), ...( seat.changes_since_report || [] ).map( ( /** @type {any} */ c ) => [ c ] ) ] ),
    block( doc, "Facts", facts ),
    block( doc, "Self-reported", claims ),
    block( doc, "Now (self-reported)", seat.now ? [ itemParts( doc, seat.now, mark ) ] : [] ),
    block( doc, "Just finished (self-reported)", ( seat.just_finished || [] ).map( ( /** @type {any} */ i ) => itemParts( doc, i, mark ) ) ),
    block( doc, "Up next (self-reported)", ( seat.up_next || [] ).map( ( /** @type {any} */ i ) => itemParts( doc, i, mark ) ) ),
    block( doc, "Blocked on (self-reported)", ( seat.blocked_on || [] ).map( ( /** @type {any} */ b ) =>
      b.kind === "item" ? [ ...mark( b.id ), `${b.why || "needs"} `, rowLink( doc, b.id ) ] : [ b.why ? `${b.kind} ${b.id}: ${b.why}` : `${b.kind} ${b.id}` ] ) ),
    block( doc, "Depends on (self-reported)", ( seat.depends_on || [] ).map( ( /** @type {any} */ d ) => [ ...mark( d.row ), `${d.why} `, rowLink( doc, d.row ) ] ) ),
    timeline.length ? timelineLane( doc, timeline ) : null,
  ];
}

/**
 * One seat's card: who it is, what it says it is doing, its flags and its buttons.
 *
 * @param {Document} doc
 * @param {any} seat
 * @param {number} depth
 * @param {boolean} stopped
 * @param {boolean} canMessage  true to make each waiting topic's 🙋 a message button
 * @returns {HTMLElement}
 */
function card( doc, seat, depth, stopped, canMessage ) {
  const root = el( doc, "li", {
    class                  : "fleet-map-card",
    "data-testid"          : "fleet-map-card",
    "data-session-id"      : seat.session_id,
    "data-work-state"      : seat.work_state || "none",
    "data-refresh-state"   : seat.refresh_state || "idle",
    "data-waiting-on-user" : seat.waiting_on_user ? "true" : "false",
  } );
  root.style.setProperty( "--fleet-depth", String( depth ) );
  const age = seat.report_age ? ` (${seat.report_age})` : "";
  root.append(
    el( doc, "span", { class : "fleet-map-who" }, `${depth ? "└─ " : ""}${seat.icon ? seat.icon + " " : ""}${seat.persona}` ),
    el( doc, "span", { class : "fleet-map-card-refresh", "data-testid" : "fleet-map-card-refresh", title : seat.as_of }, cardRefreshText( seat, stopped ) ),
    el( doc, "span", { class : "fleet-map-state" }, WORK_STATE_TEXT[ seat.work_state ] || "○ no report" ),
    el( doc, "span", { class : "fleet-map-headline", "data-testid" : "fleet-map-card-headline" },
      seat.headline ? el( doc, "span", { class : "fleet-map-claim" }, "self-reported" ) : null,
      seat.headline ? ` ${seat.headline}${age}` : seat.no_report_text || "no report" ),
    el( doc, "span", { class : "fleet-map-identity", "data-testid" : "fleet-map-card-identity" }, seat.identity_text ),
    ...( seat.flags || [] ).map( ( /** @type {any} */ flag ) => el( doc, "span",
      { class : "fleet-map-flag", "data-testid" : "fleet-map-card-flag", "data-flag-code" : flag.code }, `⚠ ${flag.text}` ) ),
    el( doc, "button", { type : "button", class : "fleet-map-clipboard", "data-testid" : "fleet-map-clipboard-btn",
      "data-session-id" : seat.session_id, "aria-label" : `Detail for ${seat.persona}` }, "📋" ),
  );
  const topics = topicList( doc, seat, canMessage );
  if ( topics ) root.append( topics );
  return root;
}

/**
 * Whether a control can hold keyboard focus now.
 *
 * @param {any} node
 * @returns {boolean}
 */
function usable( node ) {
  return !node.disabled && !node.closest( "[hidden]" );
}

/**
 * What a control is called, so that its repainted copy can be found.
 *
 * @param {Element} node
 * @returns {string}
 */
function controlName( node ) {
  return [ node.tagName, node.className, node.getAttribute( "data-session-id" ), node.getAttribute( "href" ) ].join( " " );
}

/**
 * Build the overlay controller for one page. Nothing is drawn until `open`.
 *
 * Requires:
 *     - `doc` is the page's document
 *     - `request( method, path )` resolves with the decoded body and rejects on any failure
 *     - `approveLinks()` returns the approve-link module's surface, or null when it did not load
 *     - `sender` is what the approve click sends through; `reader` reads one task row
 *     - `messaging`, when given, has `from()`, `dictate( button, textarea )` and `cancelDictation()`
 *
 * Ensures:
 *     - `open` mounts the overlay on `doc.body` and reads the snapshot; a second call does nothing
 *     - a 404 from the map route reads the stored reports instead; `request` puts `status` on its error
 *     - `close` removes it; a read still in flight is then ignored
 *     - `open` moves focus into the dialog, and `close` gives it back to what had it
 *     - Tab stays inside the open dialog, and the page's own key handlers hear nothing
 *     - Escape cancels a dictation first, then closes the message pop-up, the drawer, the overlay
 *     - with `messaging`, the 🙋 of each of a manager's waiting topics opens a message pop-up
 *       prefilled with the topic's name and `DEFAULT_MESSAGE`; without it the 🙋 is not a button
 *     - the pop-up's header drags it, and it can be made larger but not smaller than it opened
 *     - a delivered or stored message is handed to `messaging.sent`, with the response, for the history
 *     - a sent message closes the pop-up and says so; a failed one keeps the text and shows why
 *     - opening the drawer focuses its close button; closing it focuses that card's clipboard
 *     - a repaint keeps focus on the same control, or on the panel when that control cannot hold it
 *     - `handleEvent` folds one pushed update into an open overlay; a closed one ignores it,
 *       because opening reads the snapshot again
 *     - an update pushed while a request is in flight is applied after that request's answer
 *     - while a card says asking, the map is read again after the reply timeout, in case pushes were lost
 *     - if that read fails, the asking cards say no reply and the refresh is over, even after
 *       an update pushed during that read said it was still running
 *
 * @param {import("./fleet-map.js").FleetMapOptions} opts
 * @returns {import("./fleet-map.js").FleetMap}
 */
export function createFleetMap( opts ) {
  const { doc, request, approveLinks, sender, reader, messaging } = opts;
  const later  = opts.setTimeout || ( ( fn, ms ) => setTimeout( fn, ms ) );
  const cancel = opts.clearTimeout || ( ( /** @type {unknown} */ handle ) => clearTimeout( /** @type {any} */ ( handle ) ) );

  /** @type {any} */
  let nodes      = null;   // the open overlay's parts, or null when closed
  /** @type {any} */
  let snapshot   = null;
  /** @type {string | null} */
  let drawerId   = null;
  /** @type {string | null} */
  let rowText    = null;   // the task text a 📋 row link opened in the drawer
  let stopped    = false;
  let nothingDue = false;  // the last refresh asked no seat
  let busy       = false;
  /** @type {unknown[]} */
  let queued     = [];
  /** @type {unknown} */
  let cooldown   = null;
  let cooling    = false;
  let generation = 0;
  /** @type {unknown} */
  let replyWatch = null;
  /** @type {any} */
  let popup      = null;   // the open message pop-up, or null; repaints leave it alone

  const seats = () => ( snapshot && snapshot.seats ) || [];
  const canMessage = ( /** @type {any} */ seat ) => Boolean( messaging ) && isManager( seat );

  function paintHeader() {
    const state = headerState( snapshot, stopped );
    const reportsOnly = Boolean( snapshot && snapshot.reports_only );
    if ( reportsOnly ) nodes.age.textContent = REPORTS_ONLY_NOTE;
    else nodes.age.textContent = snapshot && snapshot.snapshot_age ? `Last snapshot: ${snapshot.snapshot_age}` : "";
    nodes.waiting.hidden = reportsOnly;
    // The note holds only while the snapshot's refresh asked nobody; a push can start one.
    const noteHolds = nothingDue && snapshot.refresh.asked === 0;
    nodes.summary.textContent = noteHolds ? "No seat needed asking." : state.text;
    nodes.waiting.textContent = `🙋 ${state.waiting} waiting on you`;
    nodes.waiting.setAttribute( "data-count", String( state.waiting ) );
    nodes.stop.hidden = !state.refreshing;
    nodes.refresh.disabled = busy || cooling || state.refreshing || snapshot === null;
    if ( cooling ) nodes.refresh.title = "Refresh is cooling down. Try again in a few minutes.";
    else nodes.refresh.title = reportsOnly ? "Read the stored reports again" : "Ask the seats whose report is old";
  }

  function paintCards() {
    const ordered = orderSeats( seats() );
    if ( snapshot !== null && ordered.length === 0 ) {
      nodes.cards.replaceChildren( el( doc, "li", { class : "fleet-map-empty" }, snapshot.reports_only ? "No reports yet." : "No live seats." ) );
      return;
    }
    nodes.cards.replaceChildren( ...ordered.map( ( { seat, depth } ) => card( doc, seat, depth, stopped, canMessage( seat ) ) ) );
  }

  function paintDrawer() {
    const seat = seats().find( ( /** @type {any} */ s ) => s.session_id === drawerId );
    nodes.drawer.hidden = !seat;
    if ( !seat ) {
      nodes.drawer.replaceChildren();
      nodes.drawer.removeAttribute( "data-session-id" );
      return;
    }
    nodes.drawer.setAttribute( "data-session-id", seat.session_id );
    nodes.drawer.replaceChildren( ...[
      el( doc, "header", {},
        el( doc, "h3", {}, `${seat.icon ? seat.icon + " " : ""}${seat.persona}` ),
        el( doc, "button", { type : "button", class : "fleet-map-drawer-close", "data-testid" : "fleet-map-drawer-close-btn" }, "✕" ) ),
      rowText === null ? null : el( doc, "pre", { class : "fleet-map-row-text" }, rowText ),
      ...drawerBody( doc, seat, seats(), Boolean( snapshot.reports_only ), canMessage( seat ) ),
    ].filter( Boolean ) );
  }

  // A repaint replaces or disables controls; the keyboard must not fall back to the page.
  function keepingFocus( /** @type {() => void} */ repaint ) {
    const had = /** @type {any} */ ( doc.activeElement );
    if ( !nodes.overlay.contains( had ) ) return repaint();
    const name = controlName( had );
    const same = () => [ ...nodes.overlay.querySelectorAll( had.tagName ) ].filter( ( n ) => controlName( n ) === name );
    const at   = same().indexOf( had );
    repaint();
    if ( had.isConnected && usable( had ) ) return;
    const next = same()[ at ];
    ( next && usable( next ) ? next : nodes.panel ).focus();
  }

  function paint() {
    keepingFocus( () => {
      paintHeader();
      paintCards();
      paintDrawer();
    } );
    watchReplies();
  }

  const asking = () => seats().some( ( /** @type {any} */ s ) => s.refresh_state === "asking" );

  function cancelReplyWatch() {
    if ( replyWatch !== null ) cancel( replyWatch );
    replyWatch = null;
  }

  // One timer while any card says asking. Later pushes do not push it back.
  function watchReplies() {
    if ( !asking() ) cancelReplyWatch();
    else if ( replyWatch === null ) replyWatch = later( checkReplies, REPLY_WAIT_MS );
  }

  // The reply time is up and a card still says asking. The server's map is the truth, so read it.
  function checkReplies() {
    replyWatch = null;
    if ( busy ) watchReplies();
    else load( "GET", FLEET_MAP_PATH, "The map could not be read again. Seats still being asked show no reply.", giveUpOnReplies );
  }

  function giveUpOnReplies() {
    snapshot = {
      ...snapshot,
      refresh : { ...snapshot.refresh, in_progress : false },
      seats   : seats().map( ( /** @type {any} */ s ) =>
        s.refresh_state === "asking" ? { ...s, refresh_state : "no_reply", refresh_text : null } : s ),
    };
  }

  // The server's cooldown disables the refresh button until it runs out.
  function startCooldown() {
    const seconds = ( snapshot.refresh && snapshot.refresh.cooldown_remaining_s ) || 0;
    if ( cooldown !== null ) cancel( cooldown );
    cooldown = null;
    cooling  = seconds > 0;
    if ( !cooling ) return;
    cooldown = later( () => {
      cooldown = null;
      cooling  = false;
      if ( nodes ) paintHeader();
    }, seconds * 1000 );
  }

  // The map route's answer, or the stored reports when the server has no such route. A map
  // already on screen is never swapped for the thinner reports.
  async function read( /** @type {"GET" | "POST"} */ method, /** @type {string} */ path ) {
    try {
      return await request( method, path );
    } catch ( error ) {
      const missing = /** @type {any} */ ( error ).status === 404;
      if ( !missing || ( snapshot !== null && !snapshot.reports_only ) ) throw error;
      return snapshotFromReports( await request( "GET", FLEET_REPORTS_PATH ) );
    }
  }

  /**
   * @param {"GET" | "POST"} method
   * @param {string} path
   * @param {string} failure
   * @param {() => void} [onFailure]  runs after the queued pushes are applied
   */
  async function load( method, path, failure, onFailure ) {
    const mine = generation;
    busy = true;
    nothingDue = false;
    nodes.error.hidden = true;
    keepingFocus( paintHeader );
    /** @type {any} */
    let body = null;
    try {
      body = await read( method, path );
    } catch ( error ) {
      body = null;
    }
    if ( mine !== generation ) return;
    busy = false;
    const failed = !( body && Array.isArray( body.seats ) );
    if ( !failed ) {
      snapshot = body;
      // A press that asks nobody would otherwise change nothing on screen.
      nothingDue = method === "POST" && Boolean( body.refresh ) && body.refresh.asked === 0;
      startCooldown();
    } else {
      nodes.error.textContent = failure;
      nodes.error.hidden = false;
    }
    if ( snapshot !== null ) for ( const update of queued ) snapshot = applySeatUpdate( snapshot, update );
    queued = [];
    // After the pushes: one of them may still say the refresh is running.
    if ( failed && onFailure ) onFailure();
    paint();
  }

  function openDrawer( /** @type {string | null} */ sessionId ) {
    drawerId = sessionId;
    rowText  = null;
    paintDrawer();
    nodes.drawer.querySelector( ".fleet-map-drawer-close" ).focus();
  }

  function closeDrawer() {
    const from = drawerId;
    drawerId = null;
    rowText  = null;
    paintDrawer();
    const back = [ ...nodes.cards.querySelectorAll( ".fleet-map-clipboard" ) ]
      .find( ( b ) => b.getAttribute( "data-session-id" ) === from );
    ( back || nodes.panel ).focus();
  }

  function openPopup( /** @type {string} */ sessionId, /** @type {string} */ topic ) {
    if ( popup ) closePopup();
    const seat  = seats().find( ( /** @type {any} */ s ) => s.session_id === sessionId );
    const text  = /** @type {HTMLTextAreaElement} */ ( el( doc, "textarea", { id : "fleet-map-message-text",
      "data-testid" : "fleet-map-message-text", rows : "5", "aria-label" : `Message to ${seat.persona}` } ) );
    const asked = seat.questions[ Number( topic ) ];
    text.value  = asked.title ? `About “${asked.title}” (row ${asked.row.slice( 0, 8 )}): ${DEFAULT_MESSAGE}` : DEFAULT_MESSAGE;
    const error = el( doc, "p", { class : "fleet-map-popup-error", "data-testid" : "fleet-map-message-error", role : "alert", hidden : true } );
    const send  = button( "fleet-map-popup-send", "fleet-map-message-send-btn", "Send" );
    const mic   = button( "fleet-map-popup-mic", "fleet-map-message-mic-btn", "🎤" );
    mic.setAttribute( "aria-label", "Dictate the message" );
    const shut  = button( "fleet-map-popup-close", "fleet-map-message-close-btn", "✕" );
    shut.setAttribute( "aria-label", "Close the message" );
    const root  = el( doc, "div", { class : "fleet-map-popup", "data-testid" : "fleet-map-message-popup", role : "dialog",
      "aria-label" : `Message ${seat.persona}` },
      el( doc, "header", {}, el( doc, "h3", {}, `💬 ${seat.persona}` ), shut ),
      text, error, el( doc, "footer", {}, mic, send ) );
    nodes.notice.hidden = true;
    nodes.panel.append( root );
    popup = { root, text, error, send, mic, seat, topic, endDrag : floatPopup( doc, root ) };
    text.focus();
  }

  function closePopup() {
    const from  = popup.seat.session_id;
    const topic = popup.topic;
    /** @type {any} */ ( messaging ).cancelDictation();
    popup.endDrag();
    popup.root.remove();
    popup = null;
    const back = [ ...nodes.cards.querySelectorAll( ".fleet-map-ask" ) ]
      .find( ( b ) => b.getAttribute( "data-session-id" ) === from && b.getAttribute( "data-topic" ) === topic );
    ( back || nodes.panel ).focus();
  }

  async function sendMessage() {
    const mine = popup;
    const text = mine.text.value.trim();
    const from = /** @type {any} */ ( messaging ).from();
    const fail = ( /** @type {string} */ why ) => {
      mine.error.textContent = `Not sent: ${why}`;
      mine.error.hidden = false;
      mine.send.disabled = false;
    };
    // Both pages class their mic while it records or transcribes; the words are not in the box yet.
    if ( mine.mic.matches( ".recording, .processing" ) ) return fail( "the dictation is not in the box yet. Stop the mic, then send." );
    if ( !text ) return fail( "the message is empty." );
    if ( !from ) return fail( "you are not signed in." );
    if ( !mine.seat.project ) return fail( "the map does not know this seat's project." );
    mine.error.hidden = true;
    mine.send.disabled = true;
    let body;
    try {
      body = /** @type {any} */ ( await request( "POST", messagePath( mine.seat, text, from ) ) );
    } catch ( error ) {
      if ( popup === mine ) fail( /** @type {Error} */ ( error ).message );
      return;
    }
    // A 200 can still say nobody got it. A stored message goes to the history either way, because a
    // reload will load it; the history marks an undelivered one.
    const undelivered = body && body.delivered === false;
    // The history gets it even if the pop-up has gone.
    if ( !undelivered || body.notification_id ) {
      try {
        /** @type {any} */ ( messaging ).sent( seatSenderIds( mine.seat ), text, body );
      } catch ( error ) {
        // A history that cannot take it must not leave the pop-up asking for a resend.
        console.error( "fleet map: the sent message was not added to the history", error );
      }
    }
    if ( undelivered ) {
      if ( popup === mine ) fail( body.message || "nobody received it." );
      return;
    }
    if ( popup !== mine ) return;
    closePopup();
    nodes.notice.textContent = `Sent to ${mine.seat.persona}.`;
    nodes.notice.hidden = false;
  }

  // The approve-link handlers claim their own clicks. Stopping the event here keeps a page-wide
  // listener from handling the same click a second time.
  function handleLinkClick( /** @type {any} */ ev ) {
    const lib = approveLinks();
    if ( !lib ) return false;
    const openedFor = drawerId;
    const mine      = generation;
    // The row read can answer late. It is dropped once this drawer or this overlay is gone.
    const show = ( /** @type {Element} */ _anchor, /** @type {string} */ text ) => {
      if ( mine !== generation || openedFor !== drawerId ) return;
      rowText = text;
      keepingFocus( paintDrawer );
    };
    return lib.handleApproveLinkClick( ev, ev.target, sender ) || lib.handleViewLinkClick( ev, ev.target, reader, show );
  }

  function onClick( /** @type {any} */ ev ) {
    const target = ev.target;
    if ( handleLinkClick( ev ) ) {
      ev.stopPropagation();
      return;
    }
    // A stray click on the backdrop must not throw away a message being written.
    if ( ( target === nodes.overlay && !popup ) || target.closest( ".fleet-map-close" ) ) {
      close();
    } else if ( target.closest( ".fleet-map-ask" ) ) {
      const mark = target.closest( ".fleet-map-ask" );
      openPopup( mark.getAttribute( "data-session-id" ), mark.getAttribute( "data-topic" ) );
    } else if ( target.closest( ".fleet-map-popup-close" ) ) {
      closePopup();
    } else if ( target.closest( ".fleet-map-popup-send" ) ) {
      sendMessage();
    } else if ( target.closest( ".fleet-map-popup-mic" ) ) {
      /** @type {any} */ ( messaging ).dictate( target.closest( ".fleet-map-popup-mic" ), popup.text );
    } else if ( target.closest( ".fleet-map-refresh" ) ) {
      stopped = false;
      cancelReplyWatch();
      load( "POST", FLEET_MAP_REFRESH_PATH, "The refresh did not go through. The cards show the last known state." );
    } else if ( target.closest( ".fleet-map-stop" ) ) {
      stopped = true;
      paint();
    } else if ( target.closest( ".fleet-map-drawer-close" ) ) {
      closeDrawer();
    } else if ( target.closest( ".fleet-map-clipboard" ) ) {
      openDrawer( target.closest( ".fleet-map-clipboard" ).getAttribute( "data-session-id" ) );
    }
  }

  // Tab goes round inside the dialog, or inside the pop-up on top of it. Only the two ends and a
  // stray focus need moving.
  function wrapTab( /** @type {any} */ ev ) {
    const scope = popup ? popup.root : nodes.overlay;
    const list = /** @type {any[]} */ ( [ ...scope.querySelectorAll( "button, a[href], textarea" ) ] ).filter( usable );
    const here = doc.activeElement;
    const last = list.length - 1;
    const stray = here === nodes.panel || !scope.contains( here );
    if ( !stray && here !== list[ ev.shiftKey ? 0 : last ] ) return;
    ev.preventDefault();
    list[ ev.shiftKey ? last : 0 ].focus();
  }

  // Caught on the way down: the page answers questions on Y, N and Escape, behind this dialog.
  function onKey( /** @type {any} */ ev ) {
    ev.stopPropagation();
    if ( ev.type !== "keydown" ) return;
    if ( ev.key === "Tab" ) wrapTab( ev );
    else if ( ev.key !== "Escape" ) return;
    // The recorder's own Escape listener never hears this key, so the cancel is asked for here.
    else if ( popup && /** @type {any} */ ( messaging ).cancelDictation() ) return;
    else if ( popup ) closePopup();
    else if ( drawerId !== null ) closeDrawer();
    else close();
  }

  /**
   * @param {string} name
   * @param {string} testid
   * @param {string} label
   */
  function button( name, testid, label ) {
    return el( doc, "button", { type : "button", class : name, "data-testid" : testid }, label );
  }

  function open() {
    if ( nodes ) return;
    /** @type {any} */
    const parts = {
      age     : el( doc, "span", { class : "fleet-map-age", "data-testid" : "fleet-map-snapshot-age" } ),
      summary : el( doc, "span", { class : "fleet-map-summary", "data-testid" : "fleet-map-refresh-summary" } ),
      waiting : el( doc, "span", { class : "fleet-map-waiting-count", "data-testid" : "fleet-map-waiting-count" } ),
      refresh : button( "fleet-map-refresh", "fleet-map-refresh-btn", "↻ Refresh" ),
      stop    : button( "fleet-map-stop", "fleet-map-stop-btn", "Stop" ),
      error   : el( doc, "p", { class : "fleet-map-error", "data-testid" : "fleet-map-error", role : "alert", hidden : true } ),
      notice  : el( doc, "p", { class : "fleet-map-notice", "data-testid" : "fleet-map-notice", role : "status", hidden : true } ),
      cards   : el( doc, "ul", { class : "fleet-map-cards" }, el( doc, "li", { class : "fleet-map-empty" }, "Loading…" ) ),
      drawer  : el( doc, "aside", { class : "fleet-map-drawer", "data-testid" : "fleet-map-drawer", hidden : true } ),
    };
    const closeButton = button( "fleet-map-close", "fleet-map-close-btn", "✕" );
    parts.panel = el( doc, "div", { class : "fleet-map-panel", tabindex : "-1" },
      el( doc, "header", { class : "fleet-map-header" },
        el( doc, "h2", {}, "🌐 Fleet map" ), parts.age, parts.summary, parts.waiting, parts.refresh, parts.stop, closeButton ),
      parts.error,
      parts.notice,
      el( doc, "div", { class : "fleet-map-body" }, parts.cards, parts.drawer ) );
    parts.overlay = el( doc, "div", { class : "fleet-map-overlay", "data-testid" : "fleet-map-overlay", role : "dialog", "aria-modal" : "true", "aria-label" : "Fleet map" }, parts.panel );
    parts.opener = doc.activeElement;
    nodes    = parts;
    snapshot = null;
    drawerId = null;
    rowText  = null;
    stopped    = false;
    nothingDue = false;
    cooling  = false;
    queued   = [];
    nodes.overlay.addEventListener( "click", onClick );
    doc.addEventListener( "keydown", onKey, true );
    doc.addEventListener( "keypress", onKey, true );
    doc.body.append( nodes.overlay );
    closeButton.focus();
    load( "GET", FLEET_MAP_PATH, "The fleet map could not be read." );
  }

  function close() {
    if ( !nodes ) return;
    generation += 1;
    busy = false;
    if ( cooldown !== null ) cancel( cooldown );
    cooldown = null;
    cancelReplyWatch();
    if ( popup ) closePopup();
    doc.removeEventListener( "keydown", onKey, true );
    doc.removeEventListener( "keypress", onKey, true );
    const opener = nodes.opener;
    nodes.overlay.remove();
    nodes = null;
    if ( opener && opener.isConnected ) opener.focus();
  }

  function handleEvent( /** @type {any} */ update ) {
    if ( !nodes ) return;
    if ( busy ) queued.push( update );
    if ( snapshot === null ) return;
    snapshot = applySeatUpdate( snapshot, update );
    paint();
  }

  return { open, close, handleEvent, isOpen : () => nodes !== null };
}

/**
 * Publish the factory for the classic-script page.
 *
 * @param {any} win
 */
export function publishOnWindow( win ) {
  win.LUPIN_FLEET_MAP = { createFleetMap, FLEET_MAP_EVENT };
}

/* c8 ignore next */ // load-time bridge: a node test has no window, a browser always does.
if ( typeof window !== "undefined" ) publishOnWindow( window );
