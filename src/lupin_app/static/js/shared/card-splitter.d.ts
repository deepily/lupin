// Type declaration for the shared card-splitter module.
//
// The implementation is plain JS because notifications.js has no build step.
// ReadingPaneRenderer.ts imports the same file.

/** The least height a drag leaves the card's slot, in pixels. */
export const MIN_CARD: number;

/** The least height a drag leaves the content below the card, in pixels. */
export const MIN_BODY: number;

/** Measure the least height the card's slot can have with the answer row wholly in view. */
export function answerFloor( slot: HTMLElement ): number;

/** Say how tall the card's slot is when the bar is dragged to a pointer position. */
export function cardHeight( pointerY: number, slotTop: number, paneBottom: number, barHeight: number, floor?: number ): number;

/** Wire the bar inside one reading pane; returns the function that unwires it. */
export function initCardSplitter( pane: HTMLElement ): () => void;

/** Puts the surface on a window object as `LUPIN_CARD_SPLITTER`. */
export function publishOnWindow( win: object ): void;

declare global {
    interface Window {
        LUPIN_CARD_SPLITTER?: { initCardSplitter: typeof initCardSplitter };
    }
}
