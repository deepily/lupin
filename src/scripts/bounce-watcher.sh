#!/usr/bin/env bash
# Host-side bounce watcher for the managed :7999 bounce (R2/R3 — the button path).
#
# WHY THIS EXISTS
#   The "bounce dev server" button in the web clients cannot run
#   bounce-dev-server.sh itself: that script issues `docker restart lupin-rest-dev`,
#   and the web process serving the button's request lives INSIDE that container —
#   it would be killed mid-run, taking the health poll (and the all-clear) with it.
#   So the button only DROPS a trigger file into the shared io/ mount, and THIS
#   host-side daemon — which survives the restart — sees the trigger and runs the
#   sanctioned script.
#
#   LIVENESS: this daemon stamps a heartbeat file every loop. The
#   POST /api/system/bounce endpoint reads that heartbeat's freshness and refuses
#   (503) if it is stale, so the button can never silently "succeed" while nothing
#   is actually watching. It also writes an in-progress marker around each bounce so
#   the endpoint can answer 409 ("already bouncing") instead of misreading the
#   heartbeat that goes quiet while the script runs.
#
# HANDSHAKE FILES (all under ${LUPIN_ROOT}/io/bounce, the dev container's bind mount):
#   watcher-heartbeat   epoch seconds, rewritten every loop — the liveness signal
#   bounce.trigger      written by the endpoint; claimed + deleted here
#   bounce.inprogress   epoch seconds, present only while a bounce is running
#   run-now.<job>.request  written by POST /api/jobs/<job>/run; claimed + deleted here
#
# PROMOTE EACH LANDING (row 459a500d)
#   On a host whose crontab holds the daily test promotion, this watcher also asks every PROMOTE_POLL_SECS what the
#   working branch's tip is. A tip it has not started a run for starts `cron-job.sh test-promotion landing`. It asks
#   the branch rather than a git hook, so a merge, a fast forward and a cherry-pick are all seen. While a run holds
#   the job's lock it starts nothing, and the next poll takes whatever the tip is then. So runs never overlap and
#   landings made during one collapse into one run. A run that fails or rolls back on the VM is not retried until
#   the tip moves again, so a broken commit does not reach the VM over and over; the 19:00 cron entry is the
#   backstop. A VM that answers with no sha stamp is not retried either. Two kinds of run are retried. A
#   deferred run is one: the job names its sha in deferred-tip (the VM test server was busy or unknown, or
#   another run held the lock), and the same tip is started again PROMOTE_RETRY_SECS after that. A run that did not
#   reach the VM is the other (row f8f602cb): deferred-tip then holds "<sha> unreachable", and the wait doubles
#   with each retry already made for that tip, up to PROMOTE_BACKOFF_MAX_SECS. One tip is
#   retried at most PROMOTE_RETRY_MAX times; deferred-retries holds the number of retries started for the sha in watched-tip. At the cap the
#   watcher logs one line and removes deferred-tip, and the 19:00 cron entry is the backstop. A new tip starts at 0.
#
# AT FIXED WINDOWS, CODE CHANGES ONLY (Rick, 2 Dec 2026, row f9a7a31a)
#   Before it starts a run for a new tip, the watcher asks `daily_test_promotion --landing-gate`. A tip whose changes
#   since the last promoted sha are all docs (DOCS_ONLY_DIRS and DOCS_ONLY_FILES there) is set aside: it is written to
#   watched-tip and nothing starts. Otherwise a new tip is promoted only at the promotion windows, the INI key
#   `test promotion windows` (10:00, 13:00, 16:00 and 19:00 in the app timezone): it waits when it landed on the branch
#   (the branch's reflog time) after the latest window at or before now, and the first poll at or after the next
#   window starts the newest tip. A host that was off at a window promotes at its first poll after boot.
#   The branch is the one the main checkout has out (`--branch current`), never a guess among the wip-* branches. A gate
#   that cannot decide (a detached HEAD, a missing branch, an unreadable key) answers refuse, logged once, and nothing
#   starts. Retries of the same tip, run now, boot and the 19:00 cron entry do not ask the gate.
#
# RUN NOW (row fd3f32ce)
#   A server in a container cannot run a host job: it has no host interpreter, no gcloud and no
#   host checkout. So it drops run-now.<job>.request here, and this watcher runs
#   `cron-job.sh <job> hand`, the same entry the crontab uses. The run is started as its own
#   transient systemd unit, so restarting this watcher does not kill it. A request older than
#   RUN_NOW_MAX_AGE_SECS is deleted unrun: a press must not start a deploy after the next boot.
# USAGE (run on the HOST, not in a container):
#   Sanctioned (survives reboot + respawns): install the systemd USER service ONCE
#       LUPIN_ROOT=/path/to/lupin ./src/scripts/install-bounce-watcher.sh
#   A hand-run is for dev only and dies with your shell — the button then 503s:
#       LUPIN_ROOT=/path/to/lupin ./src/scripts/bounce-watcher.sh
# The button that drops the trigger is worthless if nothing is watching, so the
# service (not a remembered by-hand start) is what makes R2 actually work.

set -uo pipefail

if [ -z "${LUPIN_ROOT:-}" ]; then
    echo "ERROR: LUPIN_ROOT is not set — export LUPIN_ROOT=/path/to/project" >&2
    exit 1
fi

BOUNCE_DIR="${LUPIN_ROOT}/io/bounce"
HEARTBEAT="${BOUNCE_DIR}/watcher-heartbeat"
TRIGGER="${BOUNCE_DIR}/bounce.trigger"
INPROGRESS="${BOUNCE_DIR}/bounce.inprogress"
BOUNCE_SCRIPT="${LUPIN_ROOT}/src/scripts/bounce-dev-server.sh"
POLL_INTERVAL="${BOUNCE_WATCHER_POLL_SECS:-2}"
JOB_RUNNER="${BOUNCE_WATCHER_RUNNER:-${LUPIN_ROOT}/src/scripts/cron-job.sh}"
JOB_DETACH="${BOUNCE_WATCHER_DETACH:-systemd}"
RUN_NOW_LOG="${LUPIN_ROOT}/io/jobs/run-now.log"
RUN_NOW_MAX_AGE_SECS=300        # longer than a bounce, which holds the loop for up to 90 s
PROMOTE_JOB="test-promotion"
PROMOTE_POLL_SECS="${BOUNCE_WATCHER_PROMOTE_SECS:-60}"      # longer than a started run takes to hold its lock
PROMOTE_DIR="${LUPIN_ROOT}/io/jobs/${PROMOTE_JOB}"
PROMOTE_SEEN="${PROMOTE_DIR}/watched-tip"      # the last tip a run was started for; outlives a restart of this watcher
PROMOTE_DEFERRED="${PROMOTE_DIR}/deferred-tip"      # written by the job; removed here when the retry starts
PROMOTE_RETRY_SECS="${BOUNCE_WATCHER_PROMOTE_RETRY_SECS:-300}"
PROMOTE_RETRY_MAX="${BOUNCE_WATCHER_PROMOTE_RETRY_MAX:-24}"      # two hours at 300 s
PROMOTE_BACKOFF_MAX_SECS="${BOUNCE_WATCHER_PROMOTE_BACKOFF_MAX_SECS:-3600}"      # longest wait before retrying an unreachable VM
PROMOTE_RETRIES="${PROMOTE_DIR}/deferred-retries"
promote_checked_at=0
promote_tip_unread=0
promote_held_tip=""      # the tip last logged as held or skipped, so each is said once
promote_refused=""      # the last refusal logged, so each is said once

# THE SWITCH (row c38a49bd). `cron job side-services enabled` in the main configuration file is read
# fresh, at most once every SWITCH_RECHECK_SECS, through lupin_mcp.cron_switch_read.read_switch, the
# same parse rule every other job uses. Off or unreadable (no default in code): the loop stays alive,
# but it stamps no heartbeat and claims no trigger, so the button answers 503 instead of pretending.
SWITCH_INI="${BOUNCE_WATCHER_INI:-${LUPIN_ROOT}/src/conf/lupin-app.ini}"
SWITCH_RECHECK_SECS="${BOUNCE_WATCHER_SWITCH_SECS:-60}"
SWITCH_PYTHON="${LUPIN_ROOT}/.venv/bin/python"
[ -x "${SWITCH_PYTHON}" ] || SWITCH_PYTHON="python3"
switch_state="unread"
switch_checked_at=0

mkdir -p "${BOUNCE_DIR}"

# A crash mid-bounce would strand the in-progress marker and make the endpoint
# answer 409 forever. Clear it on startup — if a bounce were truly running, it was
# this very process, which is not running yet.
rm -f "${INPROGRESS}"

log() { echo "[bounce-watcher] $*"; }

log "watching ${TRIGGER} (heartbeat every ${POLL_INTERVAL}s → ${HEARTBEAT})"

# Print on, off or unknown for the side-services switch, through the repository's own check
# (lupin_mcp.cron_switch_read). An unreadable key also makes that check write the job's failed
# summary, so the jobs page turns red. A missing interpreter or a failed import prints unknown, never on.
read_switch() {
    local answer
    answer="$( PYTHONPATH="${LUPIN_ROOT}/src" "${SWITCH_PYTHON}" -m lupin_mcp.cron_switch_read --job side-services --ini "${SWITCH_INI}" --root "${LUPIN_ROOT}" 2>/dev/null | tail -n 1 )"
    echo "${answer:-unknown}"
}

# Refresh switch_state when the last read is old enough, logging one line when the answer changes.
refresh_switch() {
    local now previous answer
    now="$( date +%s )"
    if [ $(( now - switch_checked_at )) -lt "${SWITCH_RECHECK_SECS}" ]; then return; fi
    switch_checked_at="${now}"
    previous="${switch_state}"
    answer="$( read_switch )"
    case "${answer}" in on|off) switch_state="${answer}" ;; *) switch_state="unknown" ;; esac
    if [ "${switch_state}" = "${previous}" ]; then return; fi
    case "${switch_state}" in
        on)      if [ "${previous}" != "unread" ]; then log "INI key 'cron job side-services enabled' is true, so the watcher runs again"; fi ;;
        off)     log "INI key 'cron job side-services enabled' is false, so the watcher stamps no heartbeat and claims no trigger until it is true" ;;
        unknown) log "ERROR: INI key 'cron job side-services enabled' is missing or holds neither true nor false, so the watcher stamps no heartbeat and claims no trigger" ;;
    esac
}

# Start one job's run, detached, so restarting this watcher does not kill it. The trigger is hand unless named.
start_job() {
    local job="$1" trigger="${2:-hand}"
    mkdir -p "$( dirname "${RUN_NOW_LOG}" )"
    log "run now: starting ${job} (output in ${RUN_NOW_LOG})"
    if [ "${JOB_DETACH}" = "systemd" ] && command -v systemd-run >/dev/null 2>&1; then
        systemd-run --user --collect --quiet --unit="lupin-run-now-${job}-$( date +%s )" \
            --property="StandardOutput=append:${RUN_NOW_LOG}" --property="StandardError=append:${RUN_NOW_LOG}" \
            "${JOB_RUNNER}" "${job}" "${trigger}" || log "run now FAILED to start ${job} through systemd-run"
    else
        setsid "${JOB_RUNNER}" "${job}" "${trigger}" >>"${RUN_NOW_LOG}" 2>&1 </dev/null &
    fi
}

# Start a promotion when the working branch has a tip no run was started for, or its run is to be retried. See PROMOTE EACH LANDING above.
promote_landings() {
    local now tip why cron_lines retries counted marked reason wait doubled how gate verdict left detail
    now="$( date +%s )"
    if [ $(( now - promote_checked_at )) -lt "${PROMOTE_POLL_SECS}" ]; then return; fi
    promote_checked_at="${now}"
    # Only the host that runs the daily promotion: a copy of this watcher anywhere else must not deploy.
    cron_lines="$( crontab -l 2>/dev/null | grep -v '^[[:space:]]*#' )"
    grep -q "# ${PROMOTE_JOB}\$" <<< "${cron_lines}" || return 0
    gate="$( PYTHONPATH="${LUPIN_ROOT}/src" LUPIN_ROOT="${LUPIN_ROOT}" "${SWITCH_PYTHON}" -m lupin_mcp.daily_test_promotion --landing-gate --now "${now}" 2>/dev/null | tail -n 1 )"
    verdict="" tip="" left="" detail=""
    read -r verdict tip left detail <<< "${gate}"
    if [ "${verdict}" = "refuse" ]; then
        if [ "${promote_refused}" != "${detail}" ]; then log "ERROR: not promoting any landing: ${detail}"; fi
        promote_refused="${detail}"
        return 0
    fi
    promote_refused=""
    if [[ ! "${tip}" =~ ^[0-9a-f]{40}$ ]]; then
        if [ "${promote_tip_unread}" -eq 0 ]; then log "ERROR: could not read the working branch tip, so no landing is promoted; run python -m lupin_mcp.daily_test_promotion --tip"; fi
        promote_tip_unread=1
        return 0
    fi
    promote_tip_unread=0
    why="the working branch is at ${tip:0:12}: promoting it"
    retries=0
    if [ "${tip}" = "$( cat "${PROMOTE_SEEN}" 2>/dev/null )" ]; then
        marked="" reason=""
        if [ -f "${PROMOTE_DEFERRED}" ]; then read -r marked reason < "${PROMOTE_DEFERRED}"; fi
        [ "${tip}" = "${marked}" ] || return 0
        counted=""
        if [ -f "${PROMOTE_RETRIES}" ]; then read -r counted < "${PROMOTE_RETRIES}"; fi
        if [[ "${counted}" =~ ^[0-9]+$ ]]; then retries=$(( 10#${counted} )); fi
        wait="${PROMOTE_RETRY_SECS}" how="was deferred"
        if [ "${reason}" = "unreachable" ]; then
            how="did not reach the VM" doubled=0
            while [ "${doubled}" -lt "${retries}" ] && [ "${wait}" -lt "${PROMOTE_BACKOFF_MAX_SECS}" ]; do
                wait=$(( wait * 2 )) doubled=$(( doubled + 1 ))
            done
            if [ "${wait}" -gt "${PROMOTE_BACKOFF_MAX_SECS}" ]; then wait="${PROMOTE_BACKOFF_MAX_SECS}"; fi
        fi
        [ $(( now - $( stat -c %Y "${PROMOTE_DEFERRED}" ) )) -ge "${wait}" ] || return 0
        if [ "${retries}" -ge "${PROMOTE_RETRY_MAX}" ]; then
            log "the run for ${tip:0:12} ${how} after ${retries} retries too: giving up; the next landing or the 19:00 cron entry runs again"
            rm -f "${PROMOTE_DEFERRED}"      # so this is said once
            return 0
        fi
        retries=$(( retries + 1 ))
        why="the run for ${tip:0:12} ${how}: trying it again (retry ${retries} of ${PROMOTE_RETRY_MAX})"
    else
        # A new tip goes through the landing gate: docs-only is set aside, and a tip that landed after the latest
        # promotion window waits for the next one. A retry above is the same tip's run, so the gate does not hold it.
        case "${verdict}" in
            skip)
                if [ "${promote_held_tip}" != "${tip}" ]; then log "not promoting ${tip:0:12}: ${detail}"; fi
                promote_held_tip="${tip}"
                mkdir -p "${PROMOTE_DIR}"
                printf '%s\n' "${tip}" > "${PROMOTE_SEEN}"      # set aside; a later code landing is diffed against the last promoted sha
                printf '0\n' > "${PROMOTE_RETRIES}"
                rm -f "${PROMOTE_DEFERRED}"
                return 0 ;;
            wait)
                if [ "${promote_held_tip}" != "${tip}" ]; then log "holding ${tip:0:12}: ${detail}"; fi
                promote_held_tip="${tip}"
                return 0 ;;
            promote) ;;
            *)
                log "ERROR: the landing gate answered '${gate}'; no landing is promoted"
                return 0 ;;
        esac
    fi
    mkdir -p "${PROMOTE_DIR}"
    flock -n "${PROMOTE_DIR}/run.lock" true || return 0      # a run is going: ask again at the next poll
    log "${why}"
    printf '%s\n' "${tip}" > "${PROMOTE_SEEN}"
    printf '%s\n' "${retries}" > "${PROMOTE_RETRIES}"      # a new tip writes 0
    rm -f "${PROMOTE_DEFERRED}"      # the run writes it again if it is to be retried again
    start_job "${PROMOTE_JOB}" landing
}

# Start every requested job and delete its request. The file name is the only input: it must be a
# plain job name, and cron-job.sh refuses a name the job registry does not hold.
run_requests() {
    local request job age
    for request in "${BOUNCE_DIR}"/run-now.*.request; do
        [ -e "${request}" ] || continue
        job="${request##*/run-now.}"
        job="${job%.request}"
        age=$(( $( date +%s ) - $( stat -c %Y "${request}" ) ))
        rm -f "${request}"
        if [ "${age}" -gt "${RUN_NOW_MAX_AGE_SECS}" ]; then log "discarded a stale run-now request (${age}s old): ${job}"; continue; fi
        if [[ ! "${job}" =~ ^[a-z0-9][a-z0-9-]*$ ]]; then log "refused a run-now request with a bad job name"; continue; fi
        start_job "${job}"
    done
}

while true; do
    refresh_switch
    if [ "${switch_state}" != "on" ]; then
        # A trigger dropped before the switch went off would fire a surprise bounce on the way back on.
        if [ -f "${TRIGGER}" ]; then rm -f "${TRIGGER}"; log "discarded a trigger seen while the switch is not on"; fi
        for request in "${BOUNCE_DIR}"/run-now.*.request; do
            if [ -e "${request}" ]; then rm -f "${request}"; log "discarded a run-now request seen while the switch is not on"; fi
        done
        sleep "${POLL_INTERVAL}"
        continue
    fi

    # Stamp liveness every loop — this is exactly what the endpoint checks.
    date +%s > "${HEARTBEAT}"

    run_requests
    promote_landings

    if [ -f "${TRIGGER}" ]; then
        # Claim the trigger by deleting it BEFORE running, so a duplicate press
        # that lands during the bounce cannot queue a second run behind this one.
        rm -f "${TRIGGER}"
        date +%s > "${INPROGRESS}"
        log "trigger seen — running the managed bounce"
        bounce_rc=0
        "${BOUNCE_SCRIPT}" --quiet || bounce_rc=$?
        if [ "${bounce_rc}" -eq 0 ]; then
            log "managed bounce completed (all-clear emitted by the server on startup)"
        else
            log "managed bounce FAILED (rc=${bounce_rc}) — see: docker logs lupin-rest-dev"
        fi
        rm -f "${INPROGRESS}"
        # Freshen the heartbeat immediately after a (possibly long) bounce so a
        # click right after does not see a stale beat from before the restart.
        date +%s > "${HEARTBEAT}"
    fi

    sleep "${POLL_INTERVAL}"
done
