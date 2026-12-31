// Type declaration for the shared pane-title module.
//
// The implementation is plain JS because notifications.js has no build step.
// ReadingPaneRenderer.ts imports the same file.

/** The title while an action-required card is in the pane. */
export const CARD_TITLE: string;

/** Say what the reading pane's header reads. */
export function paneTitle( cardInPane: boolean, entryTitle: string | null | undefined ): string;

/** Puts the surface on a window object as `LUPIN_PANE_TITLE`. */
export function publishOnWindow( win: object ): void;

declare global {
    interface Window {
        LUPIN_PANE_TITLE?: { CARD_TITLE: string; paneTitle: typeof paneTitle };
    }
}
