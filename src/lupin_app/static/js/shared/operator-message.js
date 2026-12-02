/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line, same as approve-link.js.
/**
 * The notify request for one message the operator typed to a seat, shared by both clients.
 *
 * Three senders use it: the session card of notifications.js, the session card of the multiplexer, and the
 * message pop-up of the fleet map. Each says who the message is for. The kind of message is fixed here.
 *
 * notifications.js is a classic script, so it reads this through `window.LUPIN_OPERATOR_MESSAGE`.
 */

const NOTIFY_PATH = "/api/notify";

/**
 * The request path that sends one typed message to a seat's session.
 *
 * Requires:
 *     - `message.text` is the trimmed, non-empty message
 *     - `message.targetUser` is the listener's account
 *     - `message.from` is the signed-in operator's email
 *     - `message.jobId` is the id the seat's listener filters on
 *
 * Ensures:
 *     - the path carries `direction=human_to_ai`; without it the server records `ai_to_human`
 *
 * @param {{ text: string, targetUser: string, from: string, jobId: string }} message
 * @returns {string}
 */
export function operatorMessagePath( { text, targetUser, from, jobId } ) {
  const params = new URLSearchParams( {
    message     : text,
    type        : "user_initiated_message",
    direction   : "human_to_ai",
    priority    : "medium",
    target_user : targetUser,
    sender_id   : from,
    job_id      : jobId,
  } );
  return `${NOTIFY_PATH}?${params.toString()}`;
}

/**
 * Reads a send's response body: the receipt of a kept message, or the reason nobody got it.
 *
 * A 200 can still say nobody got the message. With a stored row id the message is kept and shown marked
 * not delivered; without one nothing was kept, so the send failed. A body that could not be read
 * (null, undefined, not an object) was still accepted.
 *
 * Requires:
 *     - `body` is any parsed response body
 *
 * Ensures:
 *     - `notification_id` is present only when the body names one as a string
 *     - `delivered` is present, and `false`, only when the body says nobody got the message
 *     - `failure` is null unless `delivered === false` and there is no `notification_id`
 *     - a failure carries the server's `message`, else "nobody received it."
 *
 * @param {any} body
 * @returns {{ receipt: { notification_id?: string, delivered?: false }, failure: string | null }}
 */
export function operatorMessageReceipt( body ) {
  const reply   = body && typeof body === "object" ? body : {};
  const receipt = /** @type {{ notification_id?: string, delivered?: false }} */ ( {} );
  if ( typeof reply.notification_id === "string" ) receipt.notification_id = reply.notification_id;
  if ( reply.delivered === false ) receipt.delivered = false;
  const failed = receipt.delivered === false && receipt.notification_id === undefined;
  return { receipt, failure : failed ? ( reply.message || "nobody received it." ) : null };
}

/**
 * Publish the builder and the receipt reader for the classic-script page.
 *
 * @param {any} win
 */
export function publishOnWindow( win ) {
  win.LUPIN_OPERATOR_MESSAGE = { operatorMessagePath, operatorMessageReceipt };
}

/* c8 ignore next */ // load-time bridge: a node test has no window, a browser always does.
if ( typeof window !== "undefined" ) publishOnWindow( window );
