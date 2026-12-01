// Type declaration for the shared fleet map overlay.
//
// The implementation is plain JS because it must also load as a browser module on the classic-script
// notifications page, which has no build step. The multiplexer imports the same file.

import type { ApproveSender, TaskReader } from "./approve-link.js";

/** Reads the last known snapshot. */
export declare const FLEET_MAP_PATH: string;
/** The stored reports alone, read when the map route is not served yet. */
export declare const FLEET_REPORTS_PATH: string;
/** Asks the seats whose report is old, and answers with the snapshot at once. */
export declare const FLEET_MAP_REFRESH_PATH: string;
/** The websocket event carrying one seat's card as its answer arrives. */
export declare const FLEET_MAP_EVENT: "fleet_report_update";

/** The two click handlers the overlay takes from the approve-link module. */
export interface FleetMapApproveLinks {
    handleApproveLinkClick( ev: Event, target: Element, sender: ApproveSender ): boolean;
    handleViewLinkClick( ev: Event, target: Element, reader: TaskReader, show: ( anchor: Element, text: string, title: string ) => void ): boolean;
}

/** The prefilled text of the message pop-up. */
export declare const DEFAULT_MESSAGE: string;

/** What one page lends the message pop-up: who is signed in, and its own mic. */
export interface FleetMapMessaging {
    from(): string | null;
    dictate( button: HTMLButtonElement, textarea: HTMLTextAreaElement ): void;
    /** Cancels a dictation in the pop-up; true when there was one. */
    cancelDictation(): boolean;
    /** Files a delivered message in the seat's history under one of the `seatSenderIds` ids. */
    sent( senderIds: string[], text: string ): void;
}

/** What one page passes in. `request` resolves with the body and rejects on failure. */
export interface FleetMapOptions {
    doc            : Document;
    request        : ( method: "GET" | "POST", path: string ) => Promise<unknown>;
    approveLinks   : () => FleetMapApproveLinks | null;
    sender         : ApproveSender;
    reader         : TaskReader;
    messaging?     : FleetMapMessaging;
    setTimeout?    : ( fn: () => void, ms: number ) => unknown;
    clearTimeout?  : ( handle: unknown ) => void;
}

/** The overlay controller of one page. */
export interface FleetMap {
    open(): void;
    close(): void;
    handleEvent( update: unknown ): void;
    isOpen(): boolean;
}

/** The seats in tree order: each root followed by everyone who reports to it. */
export declare function orderSeats( seats: unknown ): Array<{ seat: any; depth: number }>;
/** The snapshot with one pushed update folded in; the given snapshot is not changed. */
export declare function applySeatUpdate( snapshot: any, update: any ): any;
/** A snapshot made from the stored reports alone, or null when the body has no list. */
export declare function snapshotFromReports( body: unknown ): any;
/** The header's refresh line and the count of seats waiting on the operator. */
export declare function headerState( snapshot: any, stopped: boolean ): { refreshing: boolean; text: string; waiting: number };
/** Whether the map says this seat is blocked on the operator. */
export declare function blockedOnOperator( seat: any ): boolean;
/** Whether the server marks this seat as a manager. */
export declare function isManager( seat: any ): boolean;
/** The request path that sends one typed message to a seat's session. */
export declare function messagePath( seat: any, text: string, from: string ): string;
/** The sender ids a seat's history card may be filed under, the likelier one first. */
export declare function seatSenderIds( seat: any ): string[];
/** Builds the overlay controller. Nothing is drawn until `open`. */
export declare function createFleetMap( opts: FleetMapOptions ): FleetMap;
/** Puts the factory on a window object as `LUPIN_FLEET_MAP`. */
export declare function publishOnWindow( win: object ): void;

declare global {
    interface Window {
        LUPIN_FLEET_MAP?: { createFleetMap: typeof createFleetMap; FLEET_MAP_EVENT: string };
    }
}
