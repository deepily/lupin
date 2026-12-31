/**
 * The time zone for the standalone pages: the server zone, else labelled UTC.
 *
 * Pages with a login call LupinAppZone.load() once; pages without one never call it and show labelled UTC.
 * The browser's own zone is never used.
 */
const LupinAppZone = (() => {

    let zoneName = null;

    /**
     * Fetch the server zone with the page login, and log an error naming app_timezone if absent.
     *
     * Requires:
     *     - auth.js is loaded, so apiCall exists
     *
     * Ensures:
     *     - the zone is the server's value, or null after any failure
     */
    async function load() {
        zoneName = null;
        try {
            const config = await apiCall( '/api/config/client' );
            zoneName = config && config.app_timezone ? config.app_timezone : null;
            if ( !zoneName ) console.error( 'Client config carries no app_timezone: times show in UTC' );
        } catch ( error ) {
            console.error( 'Failed to fetch client config: app_timezone is unset, so times show in UTC:', error );
        }
        window.LUPIN_ROW_STAMP.setConfiguredZone( zoneName );
    }

    /** Return the zone every display uses: the server zone, else UTC. */
    function zone() {
        return zoneName || 'UTC';
    }

    /** Return the label that marks a displayed time as UTC, or an empty string. */
    function label() {
        return zoneName ? '' : ' UTC';
    }

    /** Format the time of day of a date as "11:20" in the server zone. */
    function time( date ) {
        return window.LUPIN_ROW_STAMP.formatTimeOfDay( date, zoneName );
    }

    /** Format the calendar date of a date as "2026.12.31" in the server zone. */
    function day( date ) {
        return window.LUPIN_ROW_STAMP.formatDay( date, zoneName );
    }

    /** Format a date and time as "2026.12.31 at 11:20:36" in the server zone. */
    function dateTime( date ) {
        return window.LUPIN_ROW_STAMP.formatDateTime( date, zoneName );
    }

    return { load, zone, label, time, day, dateTime };
})();
