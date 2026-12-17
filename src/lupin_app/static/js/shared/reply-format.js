/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.

// How a stored reply to an ask reads on screen: the one rule both clients use.
//
// The notifications page reads the published window.LUPIN_REPLY_FORMAT; the multiplexer imports the module.

/**
 * Formats a multiple-choice response JSON into human-readable text.
 *
 * Requires:
 *   - responseJson is a JSON string or object with {answers: {...}} structure
 *
 * Ensures:
 *   - each answer's value is shown, without its header
 *   - a multi-select answer is joined with ", " and separate answers with " • "
 *   - returns the input unchanged when it does not parse or holds no answers
 *
 * @param {any} responseJson
 * @returns {any}
 */
export function formatMultipleChoiceResponse( responseJson ) {
  try {
    const parsed  = typeof responseJson === "string" ? JSON.parse( responseJson ) : responseJson;
    const answers = parsed.answers || {};

    const parts = [];
    for ( const value of Object.values( answers ) ) {
      parts.push( Array.isArray( value ) ? value.join( ", " ) : value );
    }
    return parts.join( " • " ) || responseJson;
  } catch ( e ) {
    return responseJson;  // Return raw if parsing fails
  }
}

/**
 * Formats a stored reply for display.
 *
 * Requires:
 *   - text is the reply as the server stores it
 *
 * Ensures:
 *   - a multiple-choice or batch reply ({"answers": ...}) comes back readable
 *   - any other text comes back unchanged
 *
 * @param {string} text
 * @returns {string}
 */
export function formatReplyText( text ) {
  return text.startsWith( '{"answers":' ) ? formatMultipleChoiceResponse( text ) : text;
}

/**
 * Puts the surface on a window object as `LUPIN_REPLY_FORMAT`.
 *
 * @param {any} win
 */
export function publishOnWindow( win ) {
  win.LUPIN_REPLY_FORMAT = { formatMultipleChoiceResponse, formatReplyText };
}

// The classic-script bridge: notifications.js reads the global when it is called.
/* c8 ignore next */ // tsx adds an empty never-run range at the file tail; the publish line itself is run and asserted.
publishOnWindow( globalThis );
