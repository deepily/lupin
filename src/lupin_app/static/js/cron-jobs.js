/*
 * Scheduled jobs: each cron job's on/off switch, for the legacy notifications client (rows 063fc1a8, c80ef763).
 *
 * Row c80ef763 merged the Scheduled Jobs section into the Background Jobs list. This file no longer
 * owns a section: it reads each switch from lupin-app.ini through GET /api/cron-jobs, draws a job's
 * switch for line 2 of its row (switchCells), and lets an administrator flip it with
 * PUT /api/cron-jobs/{job}/enabled. background-jobs.js owns the list, the polling and the redraw, and
 * calls load() and switchCells(); this file must load first. A flip edits the INI key the job reads
 * at its next start, or at its next tick for a loop inside a server; it does not stop a run already
 * going. Anyone who is not an administrator sees the switches read-only: the server's
 * `caller_is_admin` decides, never this file.
 *
 * Turning off an alarm job (row.alarm, set in the registry) takes two clicks: the first asks for
 * confirmation, because an alarm job being off silences what would report it (Rick, 13 Nov).
 * A switch the server could not read shows as a red "switch unreadable" note (row c38a49bd).
 *
 * Every text goes in through textContent, never innerHTML. The multiplexer has its own copy
 * (jobs/cronFormat.ts and render/BackgroundJobsRenderer.ts): the two share no renderer or store
 * (row 87812328), and its pure text rules are shared/job-format.js's (Rick, 7 December 2026).
 *
 * The queue socket's `cron_job_switch_changed` frame reaches applyEvent through notifications.js.
 * Exposes window.cronJobs for background-jobs.js, the unit tests and the console.
 */

( function() {
    "use strict";

    const LIST_URL      = "/api/cron-jobs";
    const CONFIRM_TEXT  = "Turning this off also silences what would report it. Click again to confirm.";

    let current        = { jobs : [], caller_is_admin : false };
    let pendingConfirm = null;      // the job whose turn-off is waiting for its confirming click
    let listener       = null;      // what to call when a row changed: the list's repaint

    // ─── Text rules (no DOM, no clock) ─────────────────────────────────

    // The words are shared/job-format.js's. It is a module and runs after this script, so each call reads it from the window.
    function formatChangedAt( at ) { return window.LUPIN_ROW_STAMP.formatDateTime( at, window.notificationsUI?.appTimezone ); }

    function flipFailureText( status, detail ) {
        if ( status === 403 ) return "Only an administrator can flip a job's switch.";
        if ( status === 404 ) return "The server does not know this job.";
        if ( status === 409 ) return typeof detail === "string" && detail.includes( "does not read its switch" ) ? detail : "The configuration file does not carry this job's switch yet.";
        if ( status === 422 && typeof detail === "string" && detail !== "" ) return detail;
        return "Flip failed (HTTP " + status + ").";
    }

    // ─── DOM ───────────────────────────────────────────────────────────

    function el( tag, cls, text, testid ) {
        const node = document.createElement( tag );
        if ( cls ) node.className = cls;
        if ( text !== null && text !== undefined ) node.textContent = text;
        if ( testid ) node.setAttribute( "data-testid", testid );
        return node;
    }

    // One job's switch for line 2 of its row, built by shared/switch-cells.js.
    function switchCells( row ) {
        return window.LUPIN_SWITCH_CELLS.cronSwitchCells( document, row, {
            rows: current.jobs, canFlip: current.caller_is_admin, formatTime: formatChangedAt, onFlip: () => requestFlip( row ),
        } );
    }

    // ─── Network + wiring ──────────────────────────────────────────────

    // notificationsUI.authedFetch refreshes the access token before it sends (row 399a266f).
    function authFetch( url, opts ) {
        const ui = window.notificationsUI;
        if ( ui && typeof ui.authedFetch === "function" ) return ui.authedFetch( url, opts || {} );
        console.error( "[cron-jobs] notificationsUI.authedFetch unavailable — sending an UNREFRESHED token; expect 401 after the access-token TTL" );
        const headers = Object.assign( { "Authorization": "Bearer " + ( localStorage.getItem( "lupin_access_token" ) || "" ) }, ( opts && opts.headers ) || {} );
        return fetch( url, Object.assign( {}, opts, { headers } ) );
    }

    function flipPath( job ) { return LIST_URL + "/" + encodeURIComponent( job.job ) + "/enabled"; }

    function itemFor( jobName ) {
        for ( const item of document.querySelectorAll( "#background-jobs-container .cron-item" ) ) if ( item.getAttribute( "data-job" ) === jobName ) return item;
        return null;
    }

    function showError( jobName, text ) {
        const item = itemFor( jobName );
        if ( item === null ) return;
        const note = item.querySelector( ".cron-error" );
        note.textContent = text;
        note.hidden = false;
    }

    // Ask the switch list again. Rejects with the reason, so the list can name it.
    async function load() {
        const resp = await authFetch( LIST_URL );
        if ( !resp.ok ) throw new Error( "HTTP " + resp.status );
        current = await resp.json();
        return current;
    }

    // One row came back from the server (a flip's answer, or another client's event): swap it in place and tell the list.
    function applyRow( row ) {
        const index = current.jobs.findIndex( ( j ) => j.job === row.job );
        if ( index === -1 ) return;
        current.jobs[ index ] = row;
        if ( listener !== null ) listener();
    }

    // The queue socket frame is { type, timestamp, ...row }.
    function applyEvent( frame ) {
        if ( frame === null || typeof frame !== "object" || typeof frame.job !== "string" ) return;
        applyRow( frame );
    }

    // The click handler: an alarm job's turn-off waits for a second, confirming click.
    function requestFlip( row ) {
        if ( row.alarm === true && row.enabled === true && pendingConfirm !== row.job ) {
            pendingConfirm = row.job;
            const item = itemFor( row.job );
            if ( item !== null ) item.querySelector( ".cron-flip" ).textContent = "Confirm: turn off";
            showError( row.job, CONFIRM_TEXT );
            return Promise.resolve( "confirm" );
        }
        pendingConfirm = null;
        return flip( row );
    }

    async function flip( row ) {
        try {
            const resp = await authFetch( flipPath( row ), {
                method  : "PUT",
                headers : { "Content-Type" : "application/json" },
                body    : JSON.stringify( { on : row.enabled !== true } ),
            } );
            if ( !resp.ok ) {
                const refused = await resp.json().catch( () => null );
                showError( row.job, flipFailureText( resp.status, refused === null ? null : refused.detail ) );
                return;
            }
            applyRow( await resp.json() );
        } catch ( err ) {
            showError( row.job, "Flip failed: " + String( err ) );
        }
    }

    // The rows the last load or event left in hand.
    function jobRows() { return current.jobs; }

    // Whether the server said the caller is an administrator.
    function callerCanFlip() { return current.caller_is_admin; }

    // Register what to call when a row changed: the list's repaint.
    function setChangeListener( fn ) { listener = fn; }

    // Forget a turn-off that was waiting for its confirming click.
    function resetPendingConfirm() { pendingConfirm = null; }

    window.cronJobs = {
        load, switchCells, el, authFetch, applyEvent, flip, requestFlip, flipFailureText, flipPath,
        rows         : jobRows,
        canFlip      : callerCanFlip,
        onChange     : setChangeListener,
        resetConfirm : resetPendingConfirm,
    };
} )();
