/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line (same as docPodcast.ts:1).
/**
 * The process explainer's preview viewer, at `/app/explainers/preview?id=<run id>`.
 *
 * The video is on one side and one box per narration sentence on the other, one tab per scene. A narrated run plays its narrated video,
 * and a button changes to the silent preview and back; a line above says which one is playing. The sentence being shown
 * is lit, and a box's play button plays from its sentence, by the times of the video that is playing. Each sentence has a switch for
 * who says it, when the server names more than one speaker. A sentence can be added under another, moved up or down in its scene,
 * and removed. A removed one leaves an Undo in its place until Submit. Each scene has its pause, its key point and where the key
 * point shows. A doubt about a person's own sentence can ask for it to be added to the document. Above Narrate, one list
 * holds what is still open, with one button that keeps every doubted word. Play my changes draws one scene from what is unsent. Scenes can be moved and dropped, and a dropped one brought back. A pause box the browser cannot read holds Submit back, because it would read as empty. Submit sends every scene's sentences, speakers and note at once. With no
 * note the server queues a new preview run; with one, it saves the words and the notes for Claude. While a run is working, the page asks for the run's state every three seconds. A refusal is shown
 * beside the box or the sentence it is about. The judge may refuse a sentence or key point, or fail to check it. A button beside it
 * then records the signed-in admin's own acceptance of exactly what the page shows. On words a person typed, a refusal is only advice and a check that did not run stops nothing: the
 * button reads Keep mine.
 *
 * While work runs, a panel above the video says which step runs. It adds a bar where there is a count, the time so far and
 * what is still to come. When the work ends, the panel says what came of it. That is the length, the changed sentences and the
 * open doubts, or what failed and why.
 *
 * What is typed and not sent is kept in this browser, and comes back after a refusal, a new preview or a reload.
 *
 * The server decides every rule: the length of a sentence, an empty scene, who may accept. This module only shows
 * what the server answers. Each scene has a box for notes about its chart, and Submit saves them in the run's
 * folder. Once they are sent the boxes are read-only and show the notes. The page then says whether Claude is working
 * on them, whether to start the skill again, or which new preview answers them. A run with notes sent is read-only. Narrate asks once, yes or no, and only
 * Yes sends a request, because the narration buys speech. The server decides whether a run may be narrated. The page
 * offers the button when the server says so, and only while the boxes show the words that were checked.
 */

import { ApiError } from "../api/ApiClient";
import type { ApiClient } from "../api/ApiClient";
import { ownLookup } from "../shared/ownLookup";
import { createSceneTabs } from "./sceneTabs";
import { createTypedWords, TYPED_VERSION } from "./typedWords";
import type { FieldKind, Offer, Placed } from "./typedWords";
import { createInstantPlayer, type Drawing } from "./instantPlayer";
import type { StorageService } from "../shared/StorageService";
import { formatShortStamp, readAppTimezone } from "../../shared/row-stamp.js";

/** The client settings, read for the server's time zone. */
const CONFIG_URL = "/api/config/client";
/** The view door: what the page reads of one run. */
export const VIEW_URL   = "/api/explainers/preview";
/** The Submit door: saves every scene, then queues a preview or keeps the notes for Claude. */
export const SUBMIT_URL = "/api/explainers/submit";
/** Draws one scene from what is unsent. */
export const FRAMES_URL = "/api/explainers/frames";
/** The Accept door: records a person's acceptance of one judged line. */
export const ACCEPT_URL = "/api/explainers/accept";
/** The Narrate door: queues the narration job, which buys speech. */
export const NARRATE_URL = "/api/explainers/narrate";
/** Draws the narrated video again with other pauses; it buys no speech. */
export const RELISTEN_URL = "/api/explainers/relisten";
/** The address of a viewer, by run id. */
export const VIEWER_URL = "/app/explainers/preview";
/** The codes of a refused Submit that saved the words, so the page reads the run again. */
export const SAVED_ANYWAY = [ "queue_failed" ];
/** How long the page waits between looks while a run works: three seconds. */
export const POLL_MS    = 3000;

/** The ids of the page's fixed elements. */
export const IDS = {
  doubts  : "explainer-doubts",
  title   : "explainer-title",
  stage   : "explainer-stage",
  message : "explainer-message",
  checks  : "explainer-checks",
  video   : "explainer-video",
  length  : "explainer-length",
  playing : "explainer-playing",
  switch  : "explainer-switch",
  scenes  : "explainer-scenes",
  opening : "explainer-opening",
  tabs    : "explainer-tabs",
  notePlace : "explainer-note-place",
  leftOver  : "explainer-left-over",
  submit  : "explainer-submit",
  relisten: "explainer-relisten",
  narrate    : "explainer-narrate",
  notesState : "explainer-notes-state",
  progress   : "explainer-progress",
  submitNote : "explainer-submit-note",
} as const;

/** Said when the picture is there but its checks never ended. */
export const UNCHECKED_WORDS = "The preview is drawn, but its checks did not finish. Press Submit to run them again.";

/** Said beside Submit and a ticked box: the preview starts at once, and Claude asks too. */
export const FOR_CLAUDE_WORDS = "This Submit also sends the ticked lines to Claude, who asks you on a card before adding them. The new preview starts now.";
/** Said beside Submit with a note: only a chart note waits for Claude. */
export const FOR_NOTES_WORDS  = "This Submit saves your words for Claude. The new preview follows when Claude has worked on your notes.";
/** Said after a Submit whose lines went to Claude. */
export const TOLD_WORDS       = "The ticked lines went to Claude, who asks you on a card.";
/** Said after a Submit that saved what is for Claude but could not send the message. */
export const UNTOLD_WORDS     = "What you left for Claude is saved, but the message to Claude did not go through.";

/** A person's acceptance of one line, as checks.json holds it. */
export interface Acceptance {
  by       : string;
  at       : string;
  rests_on : string;
  fault    : string | null;
}

/**
 * One narration line as the view door gives it.
 *
 * Its times are null until the preview is drawn for these words. The narrated times are null until the narration
 * records them.
 */
export interface LineView {
  number     : number;
  text       : string;
  on         : string[];
  speaker?   : string;
  result     : string | null;
  fault      : string | null;
  reason     : string | null;
  acceptance : Acceptance | null;
  accepted   : boolean;
  rests_on   : string | null;
  /** Who typed these words in the viewer, or null for Claude's. */
  written_by : string | null;
  start      : number | null;
  end        : number | null;
  narrated_start : number | null;
  narrated_end   : number | null;
}

/** What the page shows of one judged thing: a sentence or a key point. */
export type Judged = Pick<LineView, "number" | "written_by" | "result" | "fault" | "reason" | "acceptance" | "rests_on" | "accepted">;

/** One scene of the view. */
export interface SceneView {
  name  : string;
  quote : string;
  pause          : number | null;
  key_point      : string;
  key_point_page : boolean;
  /** The key point's own check, or null with no key point. */
  key_point_check? : Judged | null;
  lines : LineView[];
}

/** A quote the check found false or too short. */
export interface QuoteFault {
  scene   : string;
  quote   : string;
  fault   : string;
  nearest : string;
}

/** The notes a run holds: what was sent, and where they stand. */
export interface NotesView {
  sent_at        : string | null;
  texts          : Record<string, string>;
  answered_by    : string | null;
  claude_working : boolean;
}

/** The title card of a scene file: heading, lines under it and topic sentence. */
export interface TitleCard {
  heading : string;
  lines   : string[];
  topic   : string | null;
}

/** The step a working run is on, as its job last recorded it. */
export interface Progress {
  /** "preview", "narration" or "relisten". */
  job   : string;
  step  : string;
  words : string;
  n     : number | null;
  of    : number | null;
  /** True when the preview is drawn while the checks still run. */
  early : boolean;
}

/** What GET /api/explainers/preview answers, in the parts this page reads. */
export interface RunView {
  /** True while the checker is still working; absent from a server that never says so. */
  checks_pending? : boolean;
  /** True when the picture was drawn first and the job that was to end its checks is gone. */
  checks_unfinished? : boolean;
  /** True while a job runs on this run, or a narration waits for its turn. */
  working?        : boolean;
  progress?       : Progress | null;
  elapsed_seconds?   : number | null;
  /** True when the run records when work last started; an older run does not. */
  work_started?      : boolean;
  /** How many sentences the last Submit changed, or null. */
  changed_sentences? : number | null;
  notes           : NotesView | null;
  run_id          : string;
  answers         : string | null;
  title           : string;
  stage           : string;
  stopped_because : string | null;
  busy            : boolean;
  checks          : { result: string; cause: string | null; detail: string | null; quotes: QuoteFault[] } | null;
  target_seconds  : number;
  seconds         : number | null;
  video           : string | null;
  may_narrate     : boolean;
  /** True for a narrated run whose speech is all saved. */
  can_relisten?   : boolean;
  why_not         : string | null;
  narrator_note   : string | null;
  narrated        : boolean;
  narrated_video  : string | null;
  claim_lost      : { job_id: string; at: string; because: string } | null;
  scenes_sha256   : string;
  speakers?       : string[];
  /** The file's title card, or null with none. */
  title_card?     : TitleCard | null;
  /** The two fixed greetings, which open a video that has a topic sentence. */
  greetings?      : Array<{ speaker: string; text: string }>;
  default_pause   : number;
  key_point_limit : number;
  scenes          : SceneView[];
}

/**
 * A refusal beside one box.
 *
 * It names the scene and the box number from 1, or null for a refusal about the whole file.
 */
export interface BoxRefusal {
  scene   : string | null;
  box     : number | null;
  message : string;
}

/**
 * What a failed request comes to, for the page.
 *
 * It holds the status, the server's code, a sentence and any box refusals.
 */
export interface Refusal {
  status   : number;
  code     : string | null;
  message  : string;
  refusals : BoxRefusal[];
}

const STAGE_WORDS: Record<string, string> = {
  "queued"      : "Your words are saved. The new preview is waiting for its turn.",
  "checking"    : "Checking the quotes and the narration.",
  "drawing"     : "The checks passed. Drawing the preview.",
  "ready"       : "The preview is ready.",
  "refused"     : "The checks refused some of the words. The reasons are beside them; change the words and press Submit.",
  "cancelled"   : "This run was cancelled.",
  "dry run"     : "This was a dry run: a stand-in judge passed every sentence and nothing was drawn.",
  "narrating"   : "Buying the speech, drawing the narrated video and joining it.",
  "relistening" : "Drawing the narrated video again with your new pause. No speech is bought.",
  "interrupted" : "This run stopped part way, perhaps because the server restarted. Press Submit to try again.",
};

const FAULT_WORDS: Record<string, string> = {
  adds     : "it says something the explainer does not say",
  misleads : "it invites a misreading the video must avoid",
};

/**
 * A plain sentence for where the run stands.
 *
 * Ensures:
 *   - a failed run gives its reason
 *   - a busy folder at a stage that is not a running one says another job holds it
 *   - a run whose job lost its hold on the folder says so and why, unless another job is working on it
 *   - an unknown stage is given as it is
 */
export function stageText( view: RunView ): string {
  if ( view.stage === "failed" ) return `This run failed: ${view.stopped_because ?? "no reason was recorded"}.`;
  if ( view.busy && ![ "queued", "checking", "drawing", "narrating", "relistening" ].includes( view.stage ) ) return "Another job is working on this run now, so the words cannot change.";
  if ( view.claim_lost && !view.busy ) return `This run lost its hold on the folder and stopped. ${view.claim_lost.because}`;
  return ownLookup( STAGE_WORDS, view.stage, view.stage );
}

const STEP_NAMES: Record<string, string> = {
  waiting  : "Waiting in the queue",
  checking : "Checking the words",
  timing   : "Timing the sentences",
  speech   : "Making the speech",
  drawing  : "Drawing the scenes",
  joining  : "Joining the video",
};

const NARRATION_STEPS = [ "waiting", "speech", "drawing", "joining" ];

/** True while there is work to follow. */
export function isLive( view: RunView ): boolean {
  return view.busy || view.working === true || view.checks_pending === true;
}

/**
 * The steps of the work in the order they run, each with the name the panel gives it.
 *
 * Ensures:
 *   - a preview drawn beside its checks lists the checks last, as "Finishing the checks"
 */
export function progressSteps( progress: Progress ): Array<{ step: string; name: string }> {
  const order = progress.job !== "preview" ? NARRATION_STEPS
              : progress.early ? [ "waiting", "timing", "drawing", "joining", "checking" ] : [ "waiting", "checking", "timing", "drawing", "joining" ];
  return order.map( ( step ) => ( { step, name: step === "checking" && progress.early ? "Finishing the checks" : ownLookup( STEP_NAMES, step, step ) } ) );
}

/** A length of time as minutes and seconds, such as "3 min 35 s". */
export function durationWords( seconds: number ): string {
  const whole = Math.round( seconds );
  return whole < 60 ? `${whole} s` : `${Math.floor( whole / 60 )} min ${whole % 60} s`;
}

/** How many sentences and key points are still open before the video is narrated. */
export function countDoubts( view: RunView ): number {
  return view.scenes.flatMap( ( scene ) => [ ...scene.lines, ...( scene.key_point_check ? [ scene.key_point_check ] : [] ) ] ).filter( canAccept ).length;
}

/** What came of work that has ended: how it went, and the sentences that say so. */
export interface Outcome {
  state : "ready" | "failed" | "stopped";
  lines : string[];
}

/**
 * What the panel says once work has ended, or null when it has nothing to say.
 *
 * Ensures:
 *   - null for a run that records no work, for one with notes sent, and for a ready run with neither preview nor narration
 *   - a failure, of the run or of its narration, is given with its cause
 *   - a ready run says its length, how many sentences changed when a Submit counted them, and how many doubts are open
 */
export function outcome( view: RunView ): Outcome | null {
  if ( view.work_started !== true || view.notes !== null ) return null;
  if ( view.stage === "failed" ) return { state: "failed", lines: [ stageText( view ) ] };
  if ( view.stage === "refused" ) return { state: "failed", lines: [ stageText( view ), view.stopped_because ?? "" ] };
  if ( view.stage !== "ready" ) return { state: "stopped", lines: [ stageText( view ) ] };
  if ( view.stopped_because ) return { state: "failed", lines: [ `It failed: ${view.stopped_because}.` ] };
  const heard = view.scenes.flatMap( ( scene ) => scene.lines.map( ( line ) => line.narrated_end ?? 0 ) );
  const last  = Math.max( 0, ...heard );
  if ( !view.narrated && view.seconds === null ) return null;
  if ( view.checks_unfinished === true ) return { state: "stopped", lines: [ UNCHECKED_WORDS ] };
  const changed = view.changed_sentences ?? null;
  const lines   = view.narrated
    ? [ "Your narrated video is ready.", ...( last > 0 ? [ `It runs about ${durationWords( last )}.` ] : [] ) ]
    : [ changed === null ? "The preview is ready." : "Your new preview is ready.", `It runs ${durationWords( view.seconds as number )}.` ];
  if ( changed !== null && !view.narrated ) lines.push( changed === 0 ? "None of your sentences changed." : `${changed} of your sentences changed.` );
  const doubts = countDoubts( view );
  lines.push( doubts === 0 ? "The checker has no doubts." : `The checker has ${doubts} ${doubts === 1 ? "doubt" : "doubts"}.` );
  return { state: "ready", lines };
}

/**
 * What the page says in place of the Narrate button, or null when the button is offered.
 *
 * Ensures:
 *   - a narrated run says so
 *   - a run with notes sent, or one that a job is working on, says nothing here, because the page says why elsewhere
 *   - a run the server says may not be narrated gives the server's reason
 *   - otherwise null
 */
export function narrateWords( view: RunView ): string | null {
  if ( view.narrated ) return "This video is narrated.";
  if ( view.notes !== null || view.busy || view.working ) return "";
  if ( !view.may_narrate ) return view.why_not ?? "";
  return null;
}

/**
 * What the page says about the notes on the charts.
 *
 * Ensures:
 *   - no notes sent gives ""
 *   - notes a new run answered name that run's id
 *   - notes Claude is working on say so
 *   - notes nobody is working on say to start the skill again with this run's id
 */
export function notesText( view: RunView ): string {
  const sent = view.notes;
  if ( sent === null ) return "";
  if ( sent.answered_by !== null ) return "Your notes were answered by a new preview:";
  if ( sent.claude_working ) return "Your notes are sent. Claude is working on your notes.";
  return "Your words and notes are saved. The new preview follows when Claude has worked on them.";
}

/** Words a person typed whose check did not run: nothing is asked of them. */
const unrun = ( line: Judged ): boolean => line.result === "could not check" && line.written_by !== null && !line.accepted;

/**
 * What the page says beside one sentence about its check.
 *
 * Ensures:
 *   - an acceptance that counts names its person and time
 *   - on words a person typed, a refusal or a failed check is said as a doubt
 *   - a refusal names the fault in words and gives the judge's reason
 *   - "could not check" says so, with any reason
 *   - a pass says so, and a line with no current check gets ""
 */
export function verdictText( line: Judged, formatTime: ( iso: string ) => string ): string {
  if ( line.accepted && line.acceptance ) return `Accepted by ${line.acceptance.by} at ${formatTime( line.acceptance.at )}.`;
  if ( line.result === "refused" ) {
    const fault = line.fault ?? "";
    const opens = line.written_by ? "The checker doubts your words" : "The judge refused this sentence";
    return `${opens}: ${ownLookup( FAULT_WORDS, fault, fault )}. ${line.reason ?? ""}`.trim();
  }
  const unchecked = line.written_by ? "Not checked." : "The judge could not check this sentence.";
  if ( line.result === "could not check" ) return `${unchecked}${line.reason ? ` ${line.reason}` : ""}`;
  return line.result === "pass" ? "Passed the checks." : "";
}

/**
 * Whether Accept is offered for a line.
 *
 * It is offered when the judge refused the line or could not check it, and no acceptance counts for it.
 * Words a person typed that went unchecked need none.
 */
export function canAccept( line: Judged ): boolean {
  if ( unrun( line ) ) return false;
  return ( line.result === "refused" || line.result === "could not check" ) && !line.accepted;
}

/** Which of a run's two videos is in the player. */
export type Playing = "narrated" | "preview";

/**
 * The video the player takes, or null when the run has none to play.
 *
 * Ensures:
 *   - a current narrated video is taken, unless the person asked for the preview and there is one
 *   - a narrated video that is out of date is never taken
 */
export function videoChoice( view: RunView, wantsPreview: boolean ): { playing: Playing; address: string } | null {
  if ( view.narrated && view.narrated_video !== null && !( wantsPreview && view.video !== null ) ) return { playing: "narrated", address: view.narrated_video };
  return view.video === null ? null : { playing: "preview", address: view.video };
}

/**
 * What the page says above the player, about the video in it.
 *
 * Ensures:
 *   - the narrated video is said to have sound, and to light sentences only roughly when no times were recorded for it
 *   - the preview is said to be silent, and an out-of-date narrated video is said to be left out
 */
export function playingWords( view: RunView, playing: Playing ): string {
  if ( playing === "preview" ) {
    const stale = !view.narrated && view.narrated_video !== null;
    return stale ? "Playing the silent preview. The narrated video is out of date, so it is not played." : "Playing the silent preview. It has no sound.";
  }
  const rough = view.scenes.some( ( scene ) => scene.lines.some( ( line ) => line.narrated_start === null ) );
  return "Playing the narrated video, with sound." + ( rough ? " Its sentence times were not recorded, so the lit sentence can be about a second out." : "" );
}

/**
 * When a sentence starts and ends in the video that is playing.
 *
 * The narrated video's own times are used when the run has them, and the preview's otherwise.
 */
export function spanOf( line: LineView, playing: Playing ): { start: number | null; end: number | null } {
  if ( playing === "narrated" && line.narrated_start !== null ) return { start: line.narrated_start, end: line.narrated_end };
  return { start: line.start, end: line.end };
}

/**
 * The key of the line being shown at `seconds`, as "<scene>/<number>".
 *
 * Between and outside the lines it is null.
 */
export function lineAt( scenes: SceneView[], seconds: number, playing: Playing = "preview" ): string | null {
  for ( const scene of scenes ) {
    for ( const line of scene.lines ) {
      const { start, end } = spanOf( line, playing );
      if ( start !== null && end !== null && start <= seconds && seconds < end ) return `${scene.name}/${line.number}`;
    }
  }
  return null;
}

/**
 * What a failed request comes to.
 *
 * Ensures:
 *   - a refusal's { code, message, refusals } detail gives its code, message and box refusals
 *   - a string detail is the message
 *   - a 401 asks the person to sign in again
 *   - anything that is not an answer from the server says the server could not be reached
 */
export function refusalOf( error: unknown ): Refusal {
  if ( !( error instanceof ApiError ) ) {
    return { status: 0, code: null, message: `The server could not be reached: ${error instanceof Error ? error.message : String( error )}`, refusals: [] };
  }
  if ( error.status === 401 ) return { status: 401, code: null, message: "Your sign-in has run out. Sign in again, then reload this page.", refusals: [] };
  let detail: unknown = null;
  try {
    detail = ( JSON.parse( error.message.slice( `HTTP ${error.status} ${error.url}: `.length ) ) as { detail?: unknown } ).detail;
  } catch { /* not JSON: only the status is known */ }
  if ( typeof detail === "string" ) return { status: error.status, code: null, message: detail, refusals: [] };
  const found = detail as { code?: string; message?: string; refusals?: BoxRefusal[] } | null | undefined;
  if ( typeof found?.message !== "string" ) return { status: error.status, code: null, message: `The server answered ${error.status}.`, refusals: [] };
  return { status: error.status, code: found.code ?? null, message: found.message, refusals: found.refusals ?? [] };
}

/** A token source, as AuthManager.getToken gives it. */
type TokenSource = () => Promise<{ accessToken: string }>;

/**
 * A loader that fetches the preview with the person's token and gives a playable address.
 *
 * A video element cannot send the token itself, so the bytes are fetched here and played from a blob address.
 *
 * Ensures: the request carries `Authorization: Bearer <token>`; an answer that is not 2xx throws an Error naming the
 * status.
 */
export function videoLoader( getToken: TokenSource, fetcher: typeof fetch, urls: { createObjectURL( blob: Blob ): string } ) {
  return async ( address: string ): Promise<string> => {
    const token = await getToken();
    const resp  = await fetcher( address, { headers: { Authorization: `Bearer ${token.accessToken}` } } );
    if ( !resp.ok ) throw new Error( `The preview video could not be loaded: the server answered ${resp.status}.` );
    return urls.createObjectURL( await resp.blob() );
  };
}

/** The window's members the page uses, so a test can hand it stand-ins. */
export interface PreviewWindowLike {
  location         : { search: string };
  setTimeout       : ( callback: () => void, ms: number ) => number;
  clearTimeout     : ( handle: number | undefined ) => void;
  addEventListener : ( type: "beforeunload", listener: ( event: BeforeUnloadEvent ) => void ) => void;
}

/** What the page is built from. */
export interface PreviewDeps {
  win         : PreviewWindowLike;
  doc         : Document;
  api         : ApiClient;
  loadVideo   : ( address: string ) => Promise<string>;
  revokeVideo : ( address: string ) => void;
  formatTime  : ( iso: string ) => string;
  store       : Pick<StorageService, "getJSON" | "setJSON" | "remove">;
}

/** The handle {@link bindExplainerPreview} returns: the parts a test drives directly. */
export interface ExplainerPreview {
  load      : () => Promise<void>;
  submit    : () => Promise<void>;
  relisten  : () => Promise<void>;
  narrate   : () => Promise<void>;
  isDirty   : () => boolean;
  view      : () => RunView | null;
}

/**
 * Build the page's time formatter in the server's zone.
 *
 * Ensures:
 *   - asks the server once for app_timezone and returns a formatter that shows the short date and time in it
 *   - with no zone, or a failed request, logs an error and the formatter shows labelled UTC
 *   - the browser's own zone is never used
 */
export async function loadTimeFormatter( api: ApiClient ): Promise<( iso: string ) => string> {
  const zone = await readAppTimezone(
    () => api.get<{ app_timezone?: string }>( CONFIG_URL ),
    ( message, ...rest ) => console.error( `explainer preview: ${ String( message ) }`, ...rest ),
  );
  return ( iso ) => formatShortStamp( iso, zone );
}

/** A field of a scene the person can change: words, a speaker switch or a setting. */
type Field = HTMLTextAreaElement | HTMLSelectElement | HTMLInputElement;

/** What an offer calls each kind of field that is not a sentence. */
const OFFER_NAMES: Record<string, string> = { note: "note", pause: "pause", point: "key point", page: "key point's place",
                                              heading: "title", lines: "lines under the title", topic: "topic sentence" };

/** The places a key point can show, by the value of its list. */
const PLACE_NAMES: Record<string, string> = { chart: "Over the chart", page: "Full page" };

/** The kinds of field that hold a scene's settings. */
const SETTING_KINDS: FieldKind[] = [ "pause", "point", "page" ];

/** The opening tab's fields: the kind, the label over it and whether it holds several rows. */
const OPENING_FIELDS: Array<[ FieldKind, string, boolean ]> = [
  [ "heading", "Title", false ],
  [ "lines", "Lines under the title, one per row", true ],
  [ "topic", "Topic sentence, spoken by Mr. Radio", true ],
];
const OPENING_KINDS: FieldKind[] = OPENING_FIELDS.map( ( [ kind ] ) => kind );

/**
 * Wire the viewer page to its elements and the server, and load the run named in `?id=`.
 *
 * Ensures:
 *   - with no id, says so and asks the server nothing
 *   - every request goes through the given ApiClient, so it carries the signed-in person's token
 *   - while the run is working, its boxes are read-only, Submit and Accept are off, and the view is asked for again
 *     POLL_MS after each answer; when it stops working no further look is scheduled
 *   - leaving the page while a box, a speaker or a note differs from what is saved asks the browser to warn
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line: the never-run CJS export annotation maps onto the last function (same as consolePageUrl.ts).
export function bindExplainerPreview( deps: PreviewDeps ): ExplainerPreview {
  const { win, doc, api } = deps;
  const $        = ( id: string ): HTMLElement => doc.getElementById( id ) as HTMLElement;
  const runId    = new URLSearchParams( win.location.search ).get( "id" );
  const query    = `?id=${encodeURIComponent( runId ?? "" )}`;
  const video    = $( IDS.video ) as HTMLVideoElement;
  const switchEl = $( IDS.switch ) as HTMLButtonElement;
  let wantsPreview            = false;
  let playing: Playing        = "preview";
  const submitEl   = $( IDS.submit ) as HTMLButtonElement;
  const relistenEl = $( IDS.relisten ) as HTMLButtonElement;
  const tabs     = createSceneTabs( doc, $( IDS.tabs ), ( name, onto ) => { moveScene( name, namesOf().indexOf( onto ) ); } );
  const typed    = createTypedWords( deps.store );
  const player   = createInstantPlayer( doc, video, win );
  let wanted = new Set<string>();       // the doubted sentences ticked for the document
  let drawnFor: string | null = null;   // the hash of the words the player's scene was drawn over
  let asked                   = 0;      // only the last drawing asked for is shown
  let current: RunView | null = null;
  let timer: number | undefined = undefined;
  let videoKey                = "";
  let videoUrl                = "";
  let posting                 = false;
  let asking                  = false;
  let queued                  = false;
  let drawnView               = "";    // the view as last drawn, without the step and the time, which move alone

  const say = ( text: string ): void => {
    $( IDS.message ).textContent = text;
    $( IDS.message ).hidden      = text === "";
  };
  const areas     = ( testid: string ): Field[] => Array.from( doc.querySelectorAll<Field>( `[data-testid='${testid}']` ) );
  const boxes     = (): Field[] => areas( "explainer-box" );
  const noteBoxes = (): Field[] => areas( "explainer-note" );
  const voices    = (): Field[] => areas( "explainer-speaker" );
  const settings  = (): Field[] => SETTING_KINDS.flatMap( ( kind ) => areas( `explainer-${kind}` ) );
  const openings  = (): Field[] => OPENING_KINDS.flatMap( ( kind ) => areas( `explainer-${kind}` ) );
  const words     = (): Field[] => [ ...openings(), ...boxes(), ...voices(), ...settings() ];
  const isDirty   = ( found = words ): boolean => found().some( ( box ) => box.value !== box.dataset.saved ) || ( found === words && doc.querySelector( "[data-rearranged], [data-testid='explainer-add-doc']:checked" ) !== null );
  const locked    = (): boolean => posting || current === null || current.busy;
  // Sent notes freeze the run: the server answers 409 to any later Submit.
  const frozen    = (): boolean => locked() || current!.notes !== null;
  const changedPauses = (): Field[] => areas( "explainer-pause" ).filter( ( one ) => one.value !== one.dataset.saved );
  // Nothing but pauses is unsent: no other field, note, move, drop or tick.
  const onlyPauses    = (): boolean => changedPauses().length > 0
    && !isDirty( () => [ ...words().filter( ( one ) => one.dataset.testid !== "explainer-pause" ), ...noteBoxes() ] )
    && doc.querySelector( "[data-rearranged], [data-testid='explainer-add-doc']:checked" ) === null;
  // Saved words with no current narrated video: a relisten that did not finish, which the same button runs again.
  const canRetry      = (): boolean => !current!.narrated && !isDirty() && !isDirty( noteBoxes );
  const canHear       = (): boolean => current?.can_relisten === true && ( onlyPauses() || canRetry() );
  const enable    = (): void => {
    submitEl.disabled   = frozen();
    relistenEl.hidden   = !canHear();
    relistenEl.disabled = frozen();
    for ( const box of [ ...boxes(), ...openings() ] ) ( box as HTMLTextAreaElement ).readOnly = frozen();
    for ( const voice of voices() ) ( voice as HTMLSelectElement ).disabled = frozen();
    for ( const setting of settings() ) ( setting as HTMLInputElement ).disabled = frozen();
    doc.querySelectorAll<HTMLButtonElement>( "[data-move]" ).forEach( ( button ) => { button.disabled = frozen() || button.dataset.edge === "true"; } );
    doc.querySelectorAll<HTMLButtonElement>( "[data-testid='explainer-narrate-start'], [data-testid='explainer-narrate-yes']" ).forEach( ( button ) => { button.disabled = locked() || isDirty(); } );
    // A note can be typed while a job works; it waits in the box.
    for ( const box of noteBoxes() ) ( box as HTMLTextAreaElement ).readOnly = posting || current === null || current.notes !== null;
    doc.querySelectorAll<HTMLButtonElement>( "[data-testid='explainer-accept'], [data-testid='explainer-doubt-accept'], [data-testid='explainer-keep-all']" )
      .forEach( ( button ) => { button.disabled = locked() || isDirty(); } );
    doc.querySelectorAll<HTMLInputElement>( "[data-testid='explainer-add-doc']" ).forEach( ( tick ) => { tick.disabled = frozen(); } );
    sayForClaude();
    markTabs();
  };
  // Says, before the press, that a Submit with a ticked box or a note waits for Claude.
  const sayForClaude = (): void => {
    const ticks = Array.from( doc.querySelectorAll<HTMLInputElement>( "[data-testid='explainer-add-doc']" ) );
    for ( const tick of ticks ) ( tick.parentElement!.nextElementSibling as HTMLElement ).hidden = !tick.checked;
    const noted = current?.notes === null && noteBoxes().some( ( box ) => box.value.trim() !== "" );
    const words = noted ? FOR_NOTES_WORDS : current?.notes === null && ticks.some( ( tick ) => tick.checked ) ? FOR_CLAUDE_WORDS : "";
    $( IDS.submitNote ).textContent = words;
    $( IDS.submitNote ).hidden      = words === "";
  };
  const markTabs = (): void => {
    // The opening's offers share the scene name "" with a lost order of scenes, so they are told apart by kind.
    const opening = openings();
    const unsentOpening = opening.some( ( box ) => box.value !== box.dataset.saved ) || typed.offers().some( ( one ) => OPENING_KINDS.includes( one.kind ) );
    tabs.mark( "", { unsent: unsentOpening, refused: false } );
    doc.querySelectorAll<HTMLElement>( "[data-testid='explainer-scene']" ).forEach( ( panel ) => {
      const fields  = [ ...words(), ...noteBoxes() ].filter( ( box ) => box.dataset.scene === panel.dataset.scene );
      const offered = typed.offers().some( ( one ) => one.scene === panel.dataset.scene );
      const dropped = panel.dataset.dropped === "true";
      const unsent  = dropped || offered || panel.dataset.rearranged === "true" || fields.some( ( box ) => box.value !== box.dataset.saved );
      const doubted = doc.querySelector( `[data-testid='explainer-key-check'][data-scene='${panel.dataset.scene}'] [data-testid='explainer-accept']` ) !== null;
      const refused = doubted || panel.querySelector( "[data-refused], [data-testid='explainer-box-refusal']:not([hidden])" ) !== null;
      tabs.mark( panel.dataset.scene as string, { unsent, refused, dropped } );
    } );
  };

  function light(): void {
    const shown = current === null ? null : lineAt( current.scenes, video.currentTime, playing );
    doc.querySelectorAll<HTMLElement>( "[data-testid='explainer-line']" ).forEach( ( row ) => {
      row.classList.toggle( "is-shown", row.dataset.key === shown );
      if ( row.dataset.key === shown ) row.setAttribute( "aria-current", "true" );
      else row.removeAttribute( "aria-current" );
    } );
    tabs.follow( shown === null ? null : shown.slice( 0, shown.lastIndexOf( "/" ) ) );
  }

  function element<K extends keyof HTMLElementTagNameMap>( tag: K, testid: string, text: string ): HTMLElementTagNameMap[ K ] {
    const made          = doc.createElement( tag );
    made.dataset.testid = testid;
    made.textContent    = text;
    return made;
  }

  const acceptance = ( scene: SceneView, one: Judged ): Promise<unknown> =>
    api.post( `${ACCEPT_URL}${query}`, { scene: scene.name, line: one.number, rests_on: one.rests_on, fault: one.fault, reason: one.reason } );

  // A refusal of words a person typed only advises them.
  const isDoubt = ( one: Judged ): boolean => Boolean( one.written_by ) && canAccept( one );

  // The tick that asks for a doubted sentence to be added to the document.
  function addTick( key: string ): DocumentFragment {
    const label     = element( "label", "explainer-add-label", "" );
    const tick      = element( "input", "explainer-add-doc", "" );
    tick.type       = "checkbox";
    tick.checked    = wanted.has( key );
    tick.addEventListener( "change", () => {
      if ( tick.checked ) wanted.add( key );
      else wanted.delete( key );
      keepWanted();
      enable();
    } );
    label.append( tick, " Add to the document" );
    const said     = element( "p", "explainer-add-said", FOR_CLAUDE_WORDS );
    said.className = "explainer-add-said";
    said.hidden    = true;
    const both     = doc.createDocumentFragment();
    both.append( label, said );
    return both;
  }

  const wantedKey  = (): string => `explainer_add:${( current as RunView ).run_id}`;
  const keepWanted = (): void => {
    if ( wanted.size === 0 ) deps.store.remove( wantedKey() );
    else deps.store.setJSON( wantedKey(), [ ...wanted ], TYPED_VERSION );
  };

  // What is still open before the video is narrated: doubts about typed words, and stops on Claude's.
  function showDoubts( view: RunView ): void {
    const place = $( IDS.doubts );
    place.replaceChildren();
    const list                                  = element( "ul", "explainer-doubt-list", "" );
    list.className                              = "explainer-doubt-list";
    const doubts: Array<[ SceneView, Judged ]> = [];
    view.scenes.forEach( ( scene, index ) => {
      const pieces: Array<[ Judged, string ]> = scene.lines.map( ( line ) => [ line, line.text ] );
      if ( scene.key_point_check ) pieces.push( [ scene.key_point_check, `Key point: ${scene.key_point}` ] );
      for ( const [ one, words ] of pieces ) {
        if ( !canAccept( one ) ) continue;
        const item = element( "li", "explainer-doubt", "" );
        item.className = "explainer-doubt";
        const go   = element( "button", "explainer-doubt-go", `Scene ${index + 1}: ${words}` );
        go.type      = "button";
        go.className = "explainer-doubt-go";
        go.addEventListener( "click", () => { tabs.select( scene.name ); } );
        // One row: the sentence, why it is open, and its button when it stops the run.
        const why     = element( "span", "explainer-doubt-why", `${isDoubt( one ) ? "Doubt" : "Stops the run"}: ${one.reason ?? "not checked"}` );
        why.className = "explainer-doubt-why";
        why.title     = verdictText( one, deps.formatTime );
        item.append( go, why );
        if ( isDoubt( one ) ) doubts.push( [ scene, one ] );
        else {
          const press   = element( "button", "explainer-doubt-accept", "Accept" );
          press.type      = "button";
          press.className = "btn btn-secondary";
          const refusal = element( "p", "explainer-doubt-refusal", "" );
          refusal.className = "error-message shown-by-hidden";
          refusal.hidden    = true;
          press.addEventListener( "click", () => { void accept( scene, one, refusal ); } );
          item.append( press, refusal );
        }
        list.append( item );
      }
    } );
    if ( view.checks_pending ) place.append( element( "p", "explainer-checks-pending", "The checks are still running, so more may be listed here." ) );
    if ( list.childElementCount > 0 ) place.append( element( "p", "explainer-doubt-heading", "Open before you narrate:" ), list );
    if ( doubts.length > 0 ) {
      const all     = element( "button", "explainer-keep-all", "Keep all my words" );
      all.type      = "button";
      all.className = "btn btn-secondary";
      all.addEventListener( "click", () => { void keepAll( doubts ); } );
      place.append( all );
    }
    place.hidden = place.childElementCount === 0;
  }

  // One acceptance per doubt, in order; the first refused one ends the run of them and is said.
  async function keepAll( doubts: Array<[ SceneView, Judged ]> ): Promise<void> {
    if ( locked() || isDirty() ) return;
    say( "" );
    posting = true;
    enable();
    let failed = "";
    for ( const [ scene, one ] of doubts ) {
      try {
        await acceptance( scene, one );
      } catch ( error ) {
        failed = refusalOf( error ).message;
        break;
      }
    }
    posting = false;
    await load();
    if ( failed ) say( failed );
  }

  async function accept( scene: SceneView, line: Judged, refusalEl: HTMLElement ): Promise<void> {
    posting = true;
    enable();
    try {
      await acceptance( scene, line );
      posting = false;
      await load();
    } catch ( error ) {
      posting = false;
      refusalEl.textContent = refusalOf( error ).message;
      refusalEl.hidden      = false;
      enable();
    }
  }

  // The check of one sentence or key point: what it says, its button when one is offered, and a place for a refused press.
  function judged( scene: SceneView, one: Judged ): HTMLElement[] {
    const verdict          = element( "p", "explainer-verdict", verdictText( one, deps.formatTime ) );
    verdict.className      = "explainer-verdict";
    verdict.dataset.result = one.accepted ? "accepted" : canAccept( one ) && one.written_by ? "doubt" : unrun( one ) ? "not checked" : one.result ?? "none";
    verdict.title          = verdict.textContent as string;
    const refusal          = element( "p", "explainer-box-refusal", "" );
    refusal.className      = "error-message shown-by-hidden explainer-box-refusal";
    refusal.setAttribute( "role", "alert" );
    refusal.hidden         = true;
    if ( !canAccept( one ) ) return [ verdict, refusal ];
    const button     = element( "button", "explainer-accept", one.written_by ? "Keep mine" : "Accept this sentence" );
    button.type      = "button";
    button.className = "btn btn-secondary";
    button.title     = "Record that you accept these words as they are, under your own name";
    button.addEventListener( "click", () => { void accept( scene, one, refusal ); } );
    return [ verdict, button, refusal ];
  }

  // One offer, with "Put it back" when its field is there.
  function offerRow( offer: Offer, field: Field | null ): HTMLElement {
    const place     = element( "div", "explainer-typed", "" );
    place.className = "explainer-typed";
    const sentence  = offer.number.startsWith( "new" ) ? `a sentence you added to the scene ${offer.scene}` : `sentence ${offer.number} of the scene ${offer.scene}`;
    const where     = offer.kind === "box" ? sentence : `the ${OFFER_NAMES[ offer.kind ]} of ${OPENING_KINDS.includes( offer.kind ) ? "the opening" : `the scene ${offer.scene}`}`;
    const lead      = offer.kind === "speaker" ? `You had chosen a speaker for a sentence of the scene ${offer.scene} ("${decodeURIComponent( offer.number.split( "|" )[ 0 ] as string )}")`
                    : field === null ? `You had typed this for ${where}, which is no longer there` : "You had typed this before the words changed";
    const drop      = element( "button", "explainer-typed-drop", "Discard" );
    drop.addEventListener( "click", () => { typed.discard( offer ); showOffers(); } );
    // A setting is named with its value, since "" and a list's code say nothing.
    const chosen    = offer.kind === "page" ? PLACE_NAMES[ offer.typed ] as string : offer.typed || ( offer.kind === "pause" ? "the default" : "none" );
    const setting   = SETTING_KINDS.includes( offer.kind ) ? `You had set the ${OFFER_NAMES[ offer.kind ]} of the scene ${offer.scene}${field === null ? ", which is no longer there," : ""} to: ${chosen}` : "";
    const lost      = offer.scene === "" ? "Your moves and drops of scenes no longer fit, because the scenes changed." : `Your moves and removals in the scene ${offer.scene} were not kept, because its sentences changed.`;
    place.append( element( "p", "explainer-typed-words", offer.kind === "order" ? lost : setting || `${lead}: ${offer.typed}` ) );
    if ( field !== null ) {
      const back = element( "button", "explainer-typed-back", "Put it back" );
      back.addEventListener( "click", () => { if ( !frozen() ) { typed.accept( offer, field ); showOffers(); } } );
      place.append( back );
    }
    place.append( drop );
    for ( const button of Array.from( place.querySelectorAll( "button" ) ) ) {
      button.type      = "button";
      button.className = "btn btn-secondary";
    }
    return place;
  }

  // Each offer sits under its field; one whose field is gone is listed above the tabs.
  function showOffers(): void {
    doc.querySelectorAll( "[data-testid='explainer-typed']" ).forEach( ( row ) => { row.remove(); } );
    for ( const offer of typed.offers() ) {
      const field = areas( `explainer-${offer.kind}` ).find( ( one ) => one.dataset.scene === offer.scene && one.dataset.number === offer.number ) ?? null;
      if ( field === null ) $( IDS.leftOver ).append( offerRow( offer, null ) );
      else if ( field.value === offer.typed ) typed.discard( offer );
      else ( field.closest( "[data-testid='explainer-settings']" )?.parentElement ?? field.parentElement! ).append( offerRow( offer, field ) );
    }
    enable();
  }

  // A render rebuilds every field, so the one being typed in gets its focus and its caret back.
  function keepFocus( draw: () => void ): void {
    const had   = doc.activeElement as HTMLTextAreaElement | null;
    const field = /^(TEXTAREA|SELECT|INPUT)$/.test( had?.tagName as string ) ? had : null;
    const [ from, to ] = [ field?.selectionStart ?? 0, field?.selectionEnd ?? 0 ];
    draw();
    if ( field === null ) return;
    const again = areas( field.dataset.testid as string ).find( ( one ) => one.dataset.scene === field.dataset.scene && one.dataset.number === field.dataset.number );
    again?.focus();
    // A number box and a list have no caret to put back.
    if ( again && ( again.tagName === "TEXTAREA" || ( again as Field ).type === "text" ) ) ( again as HTMLTextAreaElement ).setSelectionRange( from, to );
  }

  // Who says one sentence. The choice is keyed on the sentence's words and on which copy of those words it is, so it follows its
  // sentence when others are added before it and never moves to another one.
  function speakerSwitch( scene: SceneView, said: string, number: string, label: string, speakers: string[] ): HTMLSelectElement {
    const voice = element( "select", "explainer-speaker", "" );
    for ( const name of new Set( [ ...speakers, said ] ) ) {
      const option = doc.createElement( "option" );
      option.value = option.textContent = name;
      voice.append( option );
    }
    voice.value          = said;
    voice.dataset.saved  = voice.value;
    voice.dataset.scene  = scene.name;
    voice.dataset.number = number;
    voice.setAttribute( "aria-label", `Who says ${label} of the scene ${scene.name}` );
    return voice;
  }

  function lineRow( scene: SceneView, line: LineView, speakers: string[] ): HTMLElement {
    const row       = element( "div", "explainer-line", "" );
    row.className   = "explainer-line";
    row.dataset.key = `${scene.name}/${line.number}`;
    const box       = element( "textarea", "explainer-box", "" );
    box.value         = line.text;
    box.dataset.saved = line.text;
    box.dataset.scene  = scene.name;
    box.dataset.number = String( line.number );
    box.rows          = 2;
    box.setAttribute( "aria-label", `Sentence ${line.number} of the scene ${scene.name}` );
    box.addEventListener( "input", () => { typed.remember( "box", box ); enable(); } );
    row.dataset.source = String( line.number );
    const play    = element( "button", "explainer-play", "▶" );
    play.type     = "button";
    play.className = "btn btn-secondary";
    play.title    = "Play from here";
    play.setAttribute( "aria-label", "Play from here" );
    play.disabled = line.start === null;
    play.addEventListener( "click", () => {
      video.currentTime = spanOf( line, playing ).start as number;
      Promise.resolve( video.play() ).catch( () => { /* the person can press play on the video */ } );
    } );
    row.append( play, box );
    if ( speakers.length > 1 ) {
      const copy  = scene.lines.filter( ( one ) => one.text === line.text && one.number < line.number ).length;
      // The words are encoded, so "|" is only this separator.
      const voice = speakerSwitch( scene, line.speaker as string, `${encodeURIComponent( line.text )}|${copy}`, `sentence ${line.number}`, speakers );
      voice.addEventListener( "change", () => { typed.remember( "speaker", voice ); enable(); } );
      row.append( voice );
    }
    row.append( ...judged( scene, line ) );
    if ( canAccept( line ) ) row.dataset.refused = "true";
    if ( isDoubt( line ) ) row.append( addTick( `${scene.name}|${line.number}|${line.text}` ) );
    row.append( ...rowButtons( scene, row, speakers ) );
    return row;
  }

  // A sentence the person added: it has words and a speaker, and nothing the server has judged or timed.
  function addedRow( scene: SceneView, placed: Placed, speakers: string[] ): HTMLElement {
    const row       = element( "div", "explainer-line", "" );
    row.className   = "explainer-line";
    row.dataset.key = `${scene.name}/${placed.id}`;
    row.dataset.source = "";
    const box         = element( "textarea", "explainer-box", "" );
    box.value         = placed.text ?? "";
    box.dataset.saved = box.value;
    box.dataset.scene  = scene.name;
    box.dataset.number = placed.id;
    box.rows          = 2;
    box.placeholder   = "The new sentence";
    box.setAttribute( "aria-label", `A new sentence of the scene ${scene.name}` );
    box.addEventListener( "input", () => { box.dataset.saved = box.value; keepOrder( row ); enable(); } );
    row.append( box );
    if ( speakers.length > 1 ) {
      const voice = speakerSwitch( scene, placed.speaker as string, placed.id, "the new sentence", speakers );
      voice.addEventListener( "change", () => { voice.dataset.saved = voice.value; keepOrder( row ); enable(); } );
      row.append( voice );
    }
    const refusal     = element( "p", "explainer-box-refusal", "" );
    refusal.className = "error-message shown-by-hidden explainer-box-refusal";
    refusal.setAttribute( "role", "alert" );
    refusal.hidden = true;
    row.append( refusal, ...rowButtons( scene, row, speakers ) );
    return row;
  }

  // The add, move and remove buttons of one sentence, and the Undo that stands in for a removed one.
  function rowButtons( scene: SceneView, row: HTMLElement, speakers: string[] ): HTMLElement[] {
    const button = ( testid: string, face: string, name: string, act: () => void ): HTMLButtonElement => {
      const made     = element( "button", testid, face );
      made.type      = "button";
      made.className = "btn btn-secondary";
      made.title     = name;
      made.setAttribute( "aria-label", name );
      made.dataset.move = testid;
      made.addEventListener( "click", () => { act(); keepOrder( row ); showEdges(); enable(); } );
      return made;
    };
    const tools     = element( "div", "explainer-tools", "" );
    tools.className = "explainer-tools";
    tools.append(
      button( "explainer-up", "↑", "Move this sentence up", () => { row.previousElementSibling!.before( row ); } ),
      button( "explainer-down", "↓", "Move this sentence down", () => { row.nextElementSibling!.after( row ); } ),
      button( "explainer-add", "+", "Add a sentence under this one", () => {
        const speaker = row.querySelector<HTMLSelectElement>( "[data-testid='explainer-speaker']" )?.value;
        const id      = `new${Date.now().toString( 36 )}${row.parentElement!.children.length}`;
        row.after( addedRow( scene, { source: null, id, removed: false, speaker }, speakers ) );
        ( row.nextElementSibling!.querySelector( "textarea" ) as HTMLTextAreaElement ).focus();
      } ),
      button( "explainer-remove", "✕", "Remove this sentence", () => { row.dataset.removed = "true"; } ),
    );
    const gone     = element( "div", "explainer-removed", "" );
    gone.className = "explainer-removed";
    gone.append( element( "span", "explainer-removed-words", "Sentence removed." ), button( "explainer-undo", "Undo", "Put this sentence back", () => { delete row.dataset.removed; } ) );
    return [ tools, gone ];
  }

  const rowsOf = ( panel: Element ): HTMLElement[] => Array.from( panel.querySelectorAll<HTMLElement>( "[data-testid='explainer-line']" ) );

  // The first sentence cannot go up, nor the last one down.
  function showEdges(): void {
    doc.querySelectorAll( "[data-testid='explainer-scene']" ).forEach( ( panel ) => {
      const rows = rowsOf( panel );
      rows.forEach( ( row, index ) => {
        ( row.querySelector( "[data-move='explainer-up']" ) as HTMLElement ).dataset.edge   = String( index === 0 );
        ( row.querySelector( "[data-move='explainer-down']" ) as HTMLElement ).dataset.edge = String( index === rows.length - 1 );
      } );
    } );
  }

  // Keeps a scene's order as the page shows it, or nothing when it is the order the server gave.
  function keepOrder( within: Element ): void {
    const panel = within.closest<HTMLElement>( "[data-testid='explainer-scene']" ) as HTMLElement;
    const scene = current!.scenes.find( ( one ) => one.name === panel.dataset.scene ) as SceneView;
    const rows: Placed[] = rowsOf( panel ).map( ( row ) => {
      const box     = row.querySelector( "textarea" ) as HTMLTextAreaElement;
      const removed = row.dataset.removed === "true";
      if ( row.dataset.source !== "" ) return { source: Number( row.dataset.source ), id: box.dataset.number as string, removed };
      return { source: null, id: box.dataset.number as string, removed, text: box.value, speaker: row.querySelector<HTMLSelectElement>( "select" )?.value };
    } );
    const asGiven = rows.filter( ( row ) => !( row.source === null && row.removed ) );
    const same    = asGiven.length === scene.lines.length && asGiven.every( ( row, index ) => !row.removed && row.source === scene.lines[ index ]!.number );
    if ( same ) delete panel.dataset.rearranged;
    else panel.dataset.rearranged = "true";
    typed.arrange( scene.name, scene.lines.map( ( line ) => line.text ), same ? null : rows );
  }


  const panels = (): HTMLElement[] => Array.from( $( IDS.scenes ).children as HTMLCollectionOf<HTMLElement> );
  const noteOf = ( name: string ): HTMLElement => Array.from( $( IDS.notePlace ).children as HTMLCollectionOf<HTMLElement> ).find( ( one ) => one.dataset.scene === name ) as HTMLElement;

  // Numbers the headings, draws the tabs in the panels' order and says which move buttons have nowhere to go.
  function showScenes(): void {
    const all  = panels();
    const kept = all.filter( ( one ) => one.dataset.dropped !== "true" );
    all.forEach( ( panel, index ) => {
      ( panel.querySelector( "h2" ) as HTMLElement ).textContent = `Scene ${index + 1}: ${panel.dataset.scene}`;
      ( panel.querySelector( "[data-move='explainer-scene-left']" ) as HTMLElement ).dataset.edge  = String( index === 0 );
      ( panel.querySelector( "[data-move='explainer-scene-right']" ) as HTMLElement ).dataset.edge = String( index === all.length - 1 );
      // The last scene kept cannot be dropped.
      ( panel.querySelector( "[data-move='explainer-scene-drop']" ) as HTMLElement ).dataset.edge  = String( kept.length === 1 );
    } );
    const opening = $( IDS.opening ).firstElementChild as HTMLElement;   // it is its own note: it has none
    tabs.render( [ { name: "", panel: opening, note: opening },
                   ...all.map( ( panel ) => ( { name: panel.dataset.scene as string, panel, note: noteOf( panel.dataset.scene as string ) } ) ) ] );
  }

  // Puts the scenes in the order given and marks the dropped ones, panels and notes alike.
  function placeScenes( order: string[], dropped: string[] ): void {
    for ( const name of order ) {
      const panel = panels().find( ( one ) => one.dataset.scene === name ) as HTMLElement;
      const note  = noteOf( name );
      for ( const one of [ panel, note ] ) {
        if ( dropped.includes( name ) ) one.dataset.dropped = "true";
        else delete one.dataset.dropped;
      }
      $( IDS.scenes ).append( panel );
      $( IDS.notePlace ).append( note );
    }
  }

  // One change of the scenes by the person: done, kept for a reload, and drawn.
  function changeScenes( order: string[], dropped: string[] ): void {
    const base = current!.scenes.map( ( scene ) => scene.name );
    const same = dropped.length === 0 && JSON.stringify( order ) === JSON.stringify( base );
    placeScenes( order, dropped );
    if ( same ) delete $( IDS.scenes ).dataset.rearranged;
    else $( IDS.scenes ).dataset.rearranged = "true";
    typed.orderScenes( same ? null : { base, order, dropped } );
    showScenes();
    enable();
  }

  const namesOf   = (): string[] => panels().map( ( one ) => one.dataset.scene as string );
  const droppedOf = (): string[] => panels().filter( ( one ) => one.dataset.dropped === "true" ).map( ( one ) => one.dataset.scene as string );

  function moveScene( name: string, to: number ): void {
    if ( frozen() ) return;
    const order = namesOf().filter( ( one ) => one !== name );
    order.splice( to, 0, name );
    changeScenes( order, droppedOf() );
  }

  // The heading's move and drop buttons, and the Undo that stands in for a dropped scene.
  function sceneButtons( name: string ): HTMLElement[] {
    const button = ( testid: string, face: string, label: string, act: () => void ): HTMLButtonElement => {
      const made     = element( "button", testid, face );
      made.type      = "button";
      made.className = "btn btn-secondary";
      made.title     = label;
      made.setAttribute( "aria-label", label );
      made.dataset.move = testid;
      made.addEventListener( "click", act );
      return made;
    };
    const head     = element( "div", "explainer-scene-head", "" );
    head.className = "explainer-scene-head";
    head.append(
      element( "h2", "explainer-scene-name", "" ),
      button( "explainer-scene-left", "←", "Move this scene earlier", () => { moveScene( name, namesOf().indexOf( name ) - 1 ); } ),
      button( "explainer-scene-right", "→", "Move this scene later", () => { moveScene( name, namesOf().indexOf( name ) + 1 ); } ),
      button( "explainer-instant-play", "Play my changes", "Play this scene with your unsent changes, without sound", () => { void playChanges( name ); } ),
      button( "explainer-scene-drop", "Drop scene", "Drop this scene", () => { changeScenes( namesOf(), [ ...droppedOf(), name ] ); } ),
    );
    ( head.firstElementChild as HTMLElement ).className = "explainer-scene-name";
    const gone     = element( "div", "explainer-scene-gone", "" );
    gone.className = "explainer-scene-gone";
    gone.append( element( "span", "explainer-scene-gone-words", "Scene dropped." ),
                 button( "explainer-scene-undo", "Undo", "Put this scene back", () => { changeScenes( namesOf(), droppedOf().filter( ( one ) => one !== name ) ); } ) );
    return [ head, gone ];
  }

  // The opening tab: the title card's words, the two fixed greetings and the topic sentence.
  function openingPanel( view: RunView ): HTMLElement {
    const panel     = element( "section", "explainer-opening", "" );
    panel.className = "explainer-scene explainer-opening";
    const card      = view.title_card;
    const saved     = [ card?.heading ?? "", ( card?.lines ?? [] ).join( "\n" ), card?.topic ?? "" ];
    panel.append( element( "h2", "explainer-opening-name", "Opening" ) );
    OPENING_FIELDS.forEach( ( [ kind, name, rows ], index ) => {
      const field          = doc.createElement( rows ? "textarea" : "input" );
      field.dataset.testid = `explainer-${kind}`;
      field.id             = `explainer-${kind}`;
      field.value          = saved[ index ]!;
      field.dataset.saved  = field.value;
      field.dataset.scene  = "";   // the opening belongs to no scene
      field.dataset.number = "";
      field.addEventListener( "input", () => { typed.remember( kind, field ); enable(); } );
      const label          = doc.createElement( "label" );
      label.htmlFor        = field.id;
      label.textContent    = name;
      if ( kind === "topic" ) {
        for ( const one of view.greetings ?? [] ) {
          const said     = element( "p", "explainer-greeting", `${one.speaker}: ${one.text}` );
          said.className = "explainer-greeting";
          panel.append( said );
        }
      }
      panel.append( label, field );
    } );
    const hint     = element( "p", "explainer-opening-hint", "With an empty topic sentence there is no spoken introduction: neither greeting is said." );
    hint.className = "explainer-opening-hint";
    panel.append( hint );
    return panel;
  }

  // A scene's pause, key point and where the key point shows, in one row.
  function settingsRow( view: RunView, scene: SceneView ): HTMLElement {
    const row     = element( "div", "explainer-settings", "" );
    row.className = "explainer-settings";
    const keep    = <F extends Field>( kind: FieldKind, field: F, value: string, name: string ): F => {
      field.dataset.testid = `explainer-${kind}`;
      field.value          = value;
      field.dataset.saved  = field.value;
      field.dataset.scene  = scene.name;
      field.dataset.number = "";
      field.setAttribute( "aria-label", `${name} of the scene ${scene.name}` );
      // A number box holding "e" or "-" has the value "": keeping that would say the pause was emptied.
      field.addEventListener( "input", () => { if ( !field.validity?.badInput ) typed.remember( kind, field ); enable(); } );
      return field;
    };
    const pause       = doc.createElement( "input" );
    pause.type        = "number";
    pause.min         = "0";
    pause.max         = "10";
    pause.step        = "0.5";
    pause.placeholder = String( view.default_pause );   // an empty box takes this pause
    const point       = doc.createElement( "input" );
    point.type        = "text";
    point.maxLength   = view.key_point_limit;
    point.placeholder = "Key point (optional)";
    const page        = doc.createElement( "select" );
    for ( const [ value, words ] of Object.entries( PLACE_NAMES ) ) {
      const option       = doc.createElement( "option" );
      option.value       = value;
      option.textContent = words;
      page.append( option );
    }
    const label = doc.createElement( "label" );
    label.append( "Pause (s) ", keep( "pause", pause, scene.pause === null ? "" : String( scene.pause ), "The pause, in seconds," ) );
    row.append( label, keep( "point", point, scene.key_point, "The key point" ), keep( "page", page, scene.key_point_page ? "page" : "chart", "Where the key point shows," ) );
    return row;
  }

  function render( view: RunView ): void {
    $( IDS.title ).textContent = view.title;
    $( IDS.stage ).textContent = stageText( view );
    const checks = view.checks;
    const notes  = checks?.result === "could not check" ? [ `The judge could not check the narration: ${checks.cause}. ${checks.detail ?? ""}`.trim() ] : [];
    if ( view.narrator_note !== null ) notes.push( view.narrator_note );
    $( IDS.checks ).textContent = notes.join( " " );
    $( IDS.checks ).hidden      = notes.length === 0;
    $( IDS.length ).textContent = view.seconds === null
      ? `No preview has been drawn for these words yet. The target is ${view.target_seconds} seconds.`
      : `The preview runs ${Math.round( view.seconds )} seconds; the target is ${view.target_seconds}.`;
    typed.open( view.run_id, view.answers );
    wanted = new Set( deps.store.getJSON<string[]>( wantedKey(), TYPED_VERSION ) ?? [] );
    if ( view.scenes_sha256 !== drawnFor ) { asked++; player.close(); }
    $( IDS.opening ).replaceChildren( openingPanel( view ) );
    const list = $( IDS.scenes );
    list.replaceChildren();
    const noteList = $( IDS.notePlace );
    noteList.replaceChildren();
    delete list.dataset.rearranged;
    view.scenes.forEach( ( scene ) => {
      const section     = element( "section", "explainer-scene", "" );
      section.className = "explainer-scene";
      section.dataset.scene = scene.name;
      section.append( ...sceneButtons( scene.name ) );
      for ( const quote of checks?.quotes ?? [] ) {
        if ( quote.scene !== scene.name ) continue;
        const fault     = element( "p", "explainer-quote-fault", `The scene's quote "${quote.quote}" ${quote.fault}. The nearest text in the explainer is: ${quote.nearest} `
                                                               + "A quote has to be fixed in the scene file; it cannot be accepted." );
        fault.className = "error-message shown-by-hidden";
        fault.dataset.refused = "true";
        section.append( fault );
      }
      const speakers = view.speakers ?? [];
      const base     = scene.lines.map( ( line ) => line.text );
      const kept     = typed.arrangement( scene.name, base );
      if ( kept === null ) for ( const line of scene.lines ) section.append( lineRow( scene, line, speakers ) );
      else {
        section.dataset.rearranged = "true";
        for ( const placed of kept ) {
          const row = placed.source === null ? addedRow( scene, placed, speakers ) : lineRow( scene, scene.lines.find( ( line ) => line.number === placed.source )!, speakers );
          if ( placed.removed ) row.dataset.removed = "true";
          section.append( row );
        }
      }
      const place         = element( "div", "explainer-notes", "" );
      place.className     = "explainer-notes";
      place.dataset.scene = scene.name;
      const note          = element( "textarea", "explainer-note", "" );
      note.value          = ownLookup<string>( view.notes?.texts ?? {}, scene.name, "" );
      note.dataset.saved  = note.value;
      note.dataset.scene  = scene.name;
      note.dataset.number = "";   // a note has no number
      note.rows           = 2;
      note.placeholder    = "Notes on this scene";
      note.setAttribute( "aria-label", `Notes on the scene ${scene.name}` );
      note.addEventListener( "input", () => { typed.remember( "note", note ); enable(); } );
      place.append( settingsRow( view, scene ) );
      if ( scene.key_point_check ) {
        const check         = element( "div", "explainer-key-check", "" );
        check.className     = "explainer-key-check";
        check.dataset.scene = scene.name;
        check.append( ...judged( scene, scene.key_point_check ) );
        place.append( check );
      }
      place.append( note );
      noteList.append( place );
      list.append( section );
    } );
    const arranged = typed.sceneOrder( view.scenes.map( ( scene ) => scene.name ) );
    if ( arranged !== null ) {
      list.dataset.rearranged = "true";
      placeScenes( arranged.order, arranged.dropped );
    }
    showScenes();
    for ( const kind of OPENING_KINDS ) {
      for ( const field of areas( `explainer-${kind}` ) ) typed.restore( kind, field );
    }
    for ( const box of boxes() ) typed.restore( "box", box );
    typed.sweep( "box", boxes() );
    for ( const voice of voices() ) typed.restore( "speaker", voice );
    typed.sweep( "speaker", voices() );
    for ( const kind of SETTING_KINDS ) {
      for ( const setting of areas( `explainer-${kind}` ) ) typed.restore( kind, setting );
      typed.sweep( kind, areas( `explainer-${kind}` ) );
    }
    // Sent notes are shown as sent, so unsent ones are left where they are for the run that answers them.
    if ( view.notes === null ) {
      for ( const note of noteBoxes() ) typed.restore( "note", note );
      typed.sweep( "note", noteBoxes() );
    }
    typed.settle( view.scenes.map( ( scene ) => scene.name ) );
    showEdges();
    showOffers();
    showNotes( view );
    showDoubts( view );
    showNarrate( view );
    showProgress( view );
    light();
    enable();
  }

  // The panel beside the video: the step that runs, or what came of the work.
  function showProgress( view: RunView ): void {
    const place = $( IDS.progress );
    place.replaceChildren();
    delete place.dataset.state;
    const add = <K extends keyof HTMLElementTagNameMap>( tag: K, testid: string, text: string ): HTMLElementTagNameMap[ K ] => {
      const made     = element( tag, testid, text );
      made.className = testid;
      place.append( made );
      return made;
    };
    if ( isLive( view ) ) {
      place.dataset.state = "working";
      const progress      = view.progress ?? null;
      add( "p", "explainer-progress-head", progress === null ? stageText( view ) : progress.words ).setAttribute( "role", "status" );
      const bar = add( "progress", "explainer-progress-bar", "" );
      bar.setAttribute( "aria-label", "Progress of this step" );
      if ( progress?.n != null && progress.of != null ) {
        bar.max   = progress.of;
        bar.value = progress.n;
      } else bar.removeAttribute( "value" );   // a bar with no value shows that something runs
      if ( view.elapsed_seconds != null ) add( "p", "explainer-progress-time", `Elapsed ${durationWords( view.elapsed_seconds )}.` );
      if ( progress !== null ) {
        const steps = progressSteps( progress );
        const now   = steps.findIndex( ( one ) => one.step === progress.step );
        const list  = add( "ol", "explainer-progress-steps", "" );
        steps.forEach( ( one, index ) => {
          const item         = element( "li", "explainer-progress-step", one.name );
          item.dataset.state = index < now ? "done" : index === now ? "now" : "todo";
          list.append( item );
        } );
        const left = steps.slice( now + 1 ).map( ( one ) => one.name.toLowerCase() );
        if ( left.length > 0 ) add( "p", "explainer-progress-left", `Still to come: ${left.join( ", then " )}.` );
      }
      if ( view.stage === "ready" && view.checks_pending ) add( "p", "explainer-progress-picture", "The picture is ready to watch below. The checks are still running." );
      place.hidden = false;
      return;
    }
    const ended  = outcome( view );
    place.hidden = ended === null;
    if ( ended === null ) return;
    place.dataset.state = ended.state;
    add( "p", "explainer-progress-head", ended.lines[ 0 ]! ).setAttribute( "role", "status" );
    for ( const line of ended.lines.slice( 1 ) ) add( "p", "explainer-progress-line", line );
    if ( ended.state !== "ready" || countDoubts( view ) === 0 ) return;
    const go     = add( "button", "explainer-progress-go", "Show the doubts" );
    go.type      = "button";
    go.className = "btn btn-secondary";
    go.addEventListener( "click", () => { $( IDS.doubts ).scrollIntoView( { block: "nearest" } ); ( $( IDS.doubts ).querySelector( "button" ) as HTMLButtonElement ).focus(); } );
  }

  function showNarrate( view: RunView ): void {
    const place = $( IDS.narrate );
    place.replaceChildren();
    const words = narrateWords( view );
    if ( words === null && queued ) {
      place.append( element( "p", "explainer-narrate-queued", "The narration is queued. This page follows it." ) );
    } else if ( words === null && asking ) {
      place.append( element( "p", "explainer-narrate-ask", "Narrating buys speech and cannot be undone. Narrate this video now?" ) );
      const yes     = element( "button", "explainer-narrate-yes", "Yes, narrate" );
      yes.type      = "button";
      yes.className = "btn btn-primary";
      yes.addEventListener( "click", () => { void narrate(); } );
      const no      = element( "button", "explainer-narrate-no", "No" );
      no.type       = "button";
      no.className  = "btn btn-secondary";
      no.addEventListener( "click", () => { asking = false; showNarrate( view ); enable(); } );
      place.append( yes, no );
    } else if ( words === null ) {
      const start     = element( "button", "explainer-narrate-start", "Narrate" );
      start.type      = "button";
      start.className = "btn btn-primary";
      start.title     = "Buys speech for the checked words and joins it to the chart";
      start.addEventListener( "click", () => { asking = true; showNarrate( view ); enable(); } );
      place.append( start );
    } else if ( words !== "" ) {
      place.append( element( "p", "explainer-narrate-words", words ) );
    }
    place.hidden = place.childElementCount === 0;
  }

  function showNotes( view: RunView ): void {
    const state = $( IDS.notesState );
    state.replaceChildren( doc.createTextNode( notesText( view ) ) );
    if ( view.notes?.answered_by ) {
      const link       = doc.createElement( "a" );
      link.dataset.testid = "explainer-notes-answer";
      link.href        = `${VIEWER_URL}?id=${encodeURIComponent( view.notes.answered_by )}`;
      link.textContent = view.notes.answered_by;
      state.append( " ", link );
    }
    state.hidden = view.notes === null;
  }

  async function showVideo( view: RunView ): Promise<void> {
    const choice = videoChoice( view, wantsPreview );
    const key    = choice === null ? "" : `${choice.address}|${view.seconds}`;
    video.hidden = choice === null;
    playing      = choice?.playing ?? "preview";
    $( IDS.playing ).textContent = choice === null ? "" : playingWords( view, playing );
    $( IDS.playing ).hidden      = choice === null;
    switchEl.textContent         = playing === "narrated" ? "Play the silent preview" : "Play the narrated video";
    switchEl.hidden              = !( view.narrated && view.narrated_video !== null && view.video !== null );
    light();
    if ( key === videoKey ) return;
    videoKey = key;
    if ( videoUrl ) deps.revokeVideo( videoUrl );
    videoUrl = "";
    video.removeAttribute( "src" );
    if ( choice === null ) return;
    try {
      const loaded = await deps.loadVideo( choice.address );
      if ( key !== videoKey ) { deps.revokeVideo( loaded ); return; }   // the other video was asked for meanwhile
      videoUrl  = loaded;
      video.src = videoUrl;
    } catch ( error ) {
      if ( key !== videoKey ) return;
      videoKey = "";
      say( ( error as Error ).message );   // loadVideo rejects with an Error
    }
  }

  // A look by the timer redraws only the panel when nothing but the step and the time moved, so a person's place is kept.
  async function load( byTimer = false ): Promise<void> {
    win.clearTimeout( timer );
    timer = undefined;
    try {
      current = await api.get<RunView>( `${VIEW_URL}${query}` );
    } catch ( error ) {
      say( refusalOf( error ).message );
      // A failed look, such as during a server restart, must not end the following of a working run.
      if ( current !== null && isLive( current ) ) timer = win.setTimeout( () => { void load( true ); }, POLL_MS );
      return;
    }
    const view = current;
    const seen = JSON.stringify( { ...view, progress: null, elapsed_seconds: null } );
    queued     = false;   // from here the view itself says whether a narration waits
    if ( byTimer && seen === drawnView ) showProgress( view );
    else keepFocus( () => { render( view ); } );
    drawnView  = seen;
    await showVideo( current );
    if ( isLive( current ) || ( current.notes !== null && current.notes.answered_by === null ) ) timer = win.setTimeout( () => { void load( true ); }, POLL_MS );
  }

  async function narrate(): Promise<void> {
    if ( locked() || isDirty() || !asking ) return;
    say( "" );
    posting = true;
    enable();
    try {
      await api.post( `${NARRATE_URL}${query}`, {} );
    } catch ( error ) {
      posting = false;
      asking  = false;
      await load();   // a refusal means the run is not as the page showed it
      say( refusalOf( error ).message );
      return;
    }
    posting = false;
    asking  = false;
    queued  = true;
    showNarrate( current as RunView );   // load() has run, so there is a view
    enable();
    await load();
  }

  // What a Submit saved is no longer unsent.
  function forgetSent(): void {
    for ( const kind of [ "box", "speaker", ...SETTING_KINDS, ...OPENING_KINDS ] as FieldKind[] ) typed.forget( kind );
    typed.clearOrder();
    wanted.clear();
    keepWanted();
  }

  // Says which pause cannot be read and shows its tab; true when there is one.
  function saidUnreadPause(): boolean {
    const unread = areas( "explainer-pause" ).find( ( one ) => one.validity?.badInput && one.closest( "[data-dropped]" ) === null );
    if ( unread ) {
      tabs.select( unread.dataset.scene as string );
      say( `The pause of the scene ${unread.dataset.scene} is not a number. Type a number from 0 to 10, or empty the box for the default.` );
    }
    return unread !== undefined;
  }

  // Sends only the changed pauses, so this press cannot change a word or buy speech.
  async function relisten(): Promise<void> {
    if ( frozen() || !canHear() ) return;
    say( "" );
    if ( saidUnreadPause() ) return;
    const pauses = Object.fromEntries( changedPauses().map( ( one ) => [ one.dataset.scene as string, one.value === "" ? null : Number( one.value ) ] ) );
    posting = true;
    enable();
    try {
      await api.post( `${RELISTEN_URL}${query}`, { scenes_sha256: current!.scenes_sha256, pauses } );
    } catch ( error ) {
      posting = false;
      const refusal = refusalOf( error );
      // The pauses are saved by then, so the page reads the run again.
      if ( refusal.code === "queue_failed" ) {
        typed.forget( "pause" );
        await load();
      }
      enable();
      showRefusals( new Map(), refusal );
      return;
    }
    posting = false;
    typed.forget( "pause" );
    await load();
  }

  // What Submit and Play my changes send, or null with the reason said when a pause cannot be read.
  function pageState( sent: RunView ) {
    say( "" );
    if ( saidUnreadPause() ) return null;
    doc.querySelectorAll<HTMLElement>( "[data-testid='explainer-box-refusal']" ).forEach( ( el ) => { el.hidden = true; } );
    const of     = ( found: Field[], name: string ): string[] => found.filter( ( one ) => one.dataset.scene === name && one.closest( "[data-removed]" ) === null ).map( ( one ) => one.value );
    // The rows that go, in the order shown, by scene.
    const going  = new Map( Array.from( doc.querySelectorAll<HTMLElement>( "[data-testid='explainer-scene']" ) )
                            .map( ( panel ) => [ panel.dataset.scene as string, { panel, rows: rowsOf( panel ).filter( ( row ) => row.dataset.removed !== "true" ) } ] ) );
    const dropped = droppedOf();
    // The scenes go in the order shown.
    const scenes = namesOf().filter( ( name ) => !dropped.includes( name ) ).map( ( name ) => {
      const scene = sent.scenes.find( ( one ) => one.name === name ) as SceneView;
      const { panel, rows } = going.get( scene.name )!;
      const set = ( kind: string ): string => of( areas( `explainer-${kind}` ), scene.name )[ 0 ] as string;
      return {
        name           : scene.name,
        boxes          : of( boxes(), scene.name ),
        ...( voices().length > 0 ? { speakers: of( voices(), scene.name ) } : {} ),
        // Sent only for a scene whose sentences were added, removed or moved.
        ...( panel.dataset.rearranged ? { sources: rows.map( ( row ) => row.dataset.source === "" ? null : Number( row.dataset.source ) ) } : {} ),
        pause          : set( "pause" ) === "" ? null : Number( set( "pause" ) ),
        key_point      : set( "point" ),
        key_point_page : set( "page" ) === "page",
        note           : of( noteBoxes(), scene.name )[ 0 ] as string,
      };
    } );
    // The server counts the boxes it is sent, from 1.
    const add_to_document = scenes.flatMap( ( { name } ) => going.get( name )!.rows.flatMap( ( row, index ) =>
      row.querySelector( "[data-testid='explainer-add-doc']:checked" ) === null ? [] : [ { scene: name, box: index + 1 } ] ) );
    // The title card goes only when the opening tab was changed; without it the server keeps the file's.
    const opened = openings();
    const title_card = opened.some( ( field ) => field.value !== field.dataset.saved )
      ? { heading: opened[ 0 ]!.value, lines: opened[ 1 ]!.value.split( "\n" ).filter( ( one ) => one.trim() !== "" ), topic: opened[ 2 ]!.value }
      : null;
    if ( title_card !== null && title_card.heading.trim() === "" ) {
      tabs.select( "" );
      say( "The opening needs a title. Type one on the Opening tab." );
      return null;
    }
    return { going, body: { scenes_sha256: sent.scenes_sha256, scenes, dropped, add_to_document, ...( title_card === null ? {} : { title_card } ) } };
  }

  type Going = NonNullable<ReturnType<typeof pageState>>[ "going" ];

  // Puts each refusal beside its sentence, shows the first one's tab and says the rest; returns what was said.
  function showRefusals( going: Going, refusal: Refusal ): string {
    const whole = [ refusal.message ];
    for ( const one of refusal.refusals ) {
      // The server counts the boxes it was sent, from 1.
      const el = going.get( one.scene as string )?.rows[ ( one.box as number ) - 1 ]?.querySelector<HTMLElement>( "[data-testid='explainer-box-refusal']" );
      if ( !el ) {
        whole.push( one.message );
        continue;
      }
      el.textContent = one.message;
      el.hidden      = false;
    }
    // The first box the server names may be on a tab that is not showing.
    const named = refusal.refusals.find( ( one ) => one.scene !== null );
    if ( named ) tabs.select( named.scene as string );
    markTabs();
    say( whole.join( " " ) );
    return whole.join( " " );
  }

  async function playChanges( name: string ): Promise<void> {
    const sent  = current as RunView;   // the button is off while there is no view
    const state = pageState( sent );
    if ( state === null ) return;
    const ask = ++asked;
    let drawing: Drawing;
    try {
      drawing = await api.post<Drawing>( `${FRAMES_URL}${query}`, { ...state.body, scene: name } );
    } catch ( error ) {
      if ( ask === asked ) showRefusals( state.going, refusalOf( error ) );
      return;
    }
    if ( ask !== asked ) return;
    drawnFor = sent.scenes_sha256;
    player.show( drawing );
  }

  async function submit(): Promise<void> {
    if ( frozen() ) return;
    const state = pageState( current as RunView );   // frozen() is true while there is no view
    if ( state === null ) return;
    const { going } = state;
    let reply: { status: string; told_claude?: boolean };
    posting = true;
    enable();
    try {
      reply = await api.post<{ status: string; told_claude?: boolean }>( `${SUBMIT_URL}${query}`, state.body );
    } catch ( error ) {
      posting = false;
      enable();
      const refusal = refusalOf( error );
      const whole = showRefusals( going, refusal );
      if ( SAVED_ANYWAY.includes( refusal.code ?? "" ) ) {
        // The words were written before the refusal, so the run's hash moved: read it again, then keep the reason shown.
        forgetSent();
        await load();
        say( whole );
      }
      return;
    }
    posting = false;
    forgetSent();
    // Notes go only with notes_sent, and a dropped scene's note does not go: it is kept as an offer.
    const noted = reply.status === "notes_sent";
    if ( noted ) typed.forget( "note", droppedOf() );
    await load();
    // The panel says what runs; this line says only what went to Claude.
    const told = reply.told_claude === false ? UNTOLD_WORDS : reply.told_claude === true && !noted ? TOLD_WORDS : "";
    say( [ noted ? "Your words and notes are saved." : "", told ].filter( ( one ) => one !== "" ).join( " " ) );
  }

  submitEl.addEventListener( "click", () => { void submit(); } );
  relistenEl.addEventListener( "click", () => { void relisten(); } );
  switchEl.addEventListener( "click", () => {
    wantsPreview = playing === "narrated";
    void showVideo( current as RunView );   // the button shows only once there is a view
  } );
  video.addEventListener( "timeupdate", light );
  win.addEventListener( "beforeunload", ( event ) => {
    if ( !isDirty() && !isDirty( noteBoxes ) ) return;
    event.preventDefault();
    event.returnValue = "";   // older browsers show their warning only when this is set
  } );

  if ( runId === null || runId === "" ) say( "This page needs a run id. Open it from the link on the preview's card." );
  else void load();
  return { load, submit, relisten, narrate, isDirty, view: () => current };
}
