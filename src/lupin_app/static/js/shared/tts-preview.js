/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line, same as approve-link.js.
/**
 * The TTS preview limiter, shared by both clients: what to speak of one notification.
 *
 * The slider fraction picks one of three stages:
 *   - 0 skips the notification, except an urgent one with a positive floor, which is cut at the floor
 *   - the feature off, 1 or more, or text shorter than minChars speaks the whole text
 *   - otherwise the text is cut forward from the fraction mark at the next boundary, or spoken whole
 *     when that cut reaches the end
 *
 * The multiplexer imports it through multiplexer/shared/ttsPreview.ts. notifications.js is a classic
 * script, so it reads it through `window.LUPIN_TTS_PREVIEW`.
 * Background: src/rnd/v0.1.7/2026.05.22-tts-limiter-boundary-scan.md.
 */

// Abbreviations whose periods are not boundaries. Masking keeps the length, so every index stays valid.
const ABBREVIATIONS = [
  "Mr.", "Mrs.", "Ms.", "Mx.", "Dr.", "Prof.", "Sr.", "Jr.", "Rev.",
  "St.", "Mt.", "Ft.", "Ave.", "Blvd.", "Rd.",
  "vs.", "e.g.", "i.e.", "etc.", "viz.", "cf.", "No.",
  "a.m.", "p.m.", "A.M.", "P.M.",
];
const ABBR_MASK          = "\u0001";   // SOH, which never appears in real TTS text
const SENTENCE_TERMINALS = ".!?;";
const DASHES             = "—–";   // em dash and en dash; the hyphen-minus is not a boundary

/**
 * What the limiter decided: speak the whole text, speak a cut, or speak nothing.
 *
 * @typedef {"full" | "preview" | "skip"} TtsPreviewStage
 */

/**
 * The limiter's inputs: the slider position and the server's settings.
 *
 * @typedef {object} TtsPreviewSettings
 * @property {number}  fraction              the slider fraction, from 0 to 1.
 * @property {boolean} enabled               INI `tts preview enabled`.
 * @property {number}  minChars              INI `tts preview min chars`.
 * @property {number} [urgentFloorFraction]  INI `tts urgent floor fraction`; absent or 0 keeps urgent silent at 0.
 */

/**
 * The limiter's answer: the stage and the text to speak.
 *
 * @typedef {object} TtsPreview
 * @property {TtsPreviewStage} stage
 * @property {string}          text   what to speak; "" for "skip"
 */

/**
 * Cut `text` to about `fraction` of its length, then forward to the next boundary.
 *
 * Requires:
 *     - fraction is a number; 1 or more returns the whole text
 *
 * Ensures:
 *     - "" for empty or non-string text; the trimmed text when fraction is 1 or more
 *     - otherwise scans forward from ceil( length × fraction ) for the first newline, em or en dash,
 *       or `.!?;` followed by whitespace or the end, and cuts after it
 *     - with no boundary, cuts at the next space, so the cut never grows to the whole text by itself
 *     - abbreviation periods (Mr., e.g., a.m.) are never boundaries
 *
 * @param {string} text
 * @param {number} fraction
 * @returns {string}
 */
export function truncateAtBoundary( text, fraction ) {
  if ( !text || typeof text !== "string" ) return "";
  if ( fraction >= 1 ) return text.trim();

  let masked = text;
  for ( const abbr of ABBREVIATIONS ) {
    masked = masked.split( abbr ).join( abbr.replace( /\./g, ABBR_MASK ) );
  }

  const targetPos = Math.ceil( masked.length * fraction );

  let cut = -1;
  for ( let i = targetPos; i < masked.length; i++ ) {
    const ch   = /** @type {string} */ ( masked[ i ] );
    const next = masked[ i + 1 ];   // undefined at the end of the text
    if ( ch === "\n" || DASHES.includes( ch ) ) {
      cut = i;
      break;
    }
    if ( SENTENCE_TERMINALS.includes( ch ) && ( next === undefined || /\s/.test( next ) ) ) {
      cut = i;
      break;
    }
  }

  let slice;
  if ( cut !== -1 ) {
    slice = masked.slice( 0, cut + 1 );
  } else {
    const ws = masked.indexOf( " ", targetPos );
    slice = ws === -1 ? masked : masked.slice( 0, ws );
  }

  return slice.split( ABBR_MASK ).join( "." ).trim();
}

/**
 * Decide what, if anything, to speak for one notification.
 *
 * Requires:
 *     - settings.fraction is in [0, 1]
 *     - priority is the notification's priority, when known
 *
 * Ensures:
 *     - { stage: "skip", text: "" } when the slider is at 0, checked first so it holds while the
 *       feature flag is still loading; an "urgent" priority with a positive urgentFloorFraction is
 *       cut at that floor instead
 *     - { stage: "full", text } when disabled, at 1 or more, shorter than minChars, or when the
 *       boundary cut reaches the end of the text
 *     - { stage: "preview", text: <cut> } otherwise
 *
 * @param {string} text
 * @param {TtsPreviewSettings} settings
 * @param {string} [priority]
 * @returns {TtsPreview}
 */
export function computeTtsPreview( text, settings, priority ) {
  if ( settings.fraction === 0 ) {
    const floor = settings.urgentFloorFraction || 0;
    if ( priority !== "urgent" || floor <= 0 ) return { stage : "skip", text : "" };
    return computeTtsPreview( text, { ...settings, fraction : floor } );
  }

  if ( !settings.enabled || settings.fraction >= 1 || text.length < settings.minChars ) {
    return { stage : "full", text };
  }

  const preview = truncateAtBoundary( text, settings.fraction );
  if ( preview.length >= text.trim().length ) return { stage : "full", text };

  return { stage : "preview", text : preview };
}

/**
 * Publish the limiter for the classic-script page.
 *
 * @param {any} win
 */
export function publishOnWindow( win ) {
  win.LUPIN_TTS_PREVIEW = { computeTtsPreview, truncateAtBoundary };
}

/* c8 ignore next */ // load-time bridge: a node test has no window, a browser always does.
if ( typeof window !== "undefined" ) publishOnWindow( window );
