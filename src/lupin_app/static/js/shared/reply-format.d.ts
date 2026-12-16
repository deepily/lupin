// Type declaration for the shared reply-format module.
//
// The implementation is plain JS because notifications.js has no build step.
// NotificationStore.ts imports the same file.

/** Formats a multiple-choice response JSON into human-readable text. */
export function formatMultipleChoiceResponse( responseJson: unknown ): unknown;

/** Formats a stored reply for display; text that is not an answers object is unchanged. */
export function formatReplyText( text: string ): string;

/** Puts the surface on a window object as `LUPIN_REPLY_FORMAT`. */
export function publishOnWindow( win: object ): void;

declare global {
    interface Window {
        LUPIN_REPLY_FORMAT?: { formatMultipleChoiceResponse: typeof formatMultipleChoiceResponse; formatReplyText: typeof formatReplyText };
    }
}
