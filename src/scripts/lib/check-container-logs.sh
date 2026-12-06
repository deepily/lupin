#!/usr/bin/env bash
#
# check-container-logs.sh — warn when `docker logs` cannot read a container's whole log (row 4b99211e).
#
# Source it, then call probe_container_logs <container>. It needs the caller's say_ok, say_warn and remedy
# functions. It never fails the caller: every answer other than a clean read is a warning.
#
# Why a full read: after the 2026-11-30 host crash, `docker logs lupin-rest-dev` failed with
# "invalid character '\x00' looking for beginning of value" while `docker logs --tail 3` still worked,
# so a tail-only look would have reported the log as fine.
#
# The container's own stdout is thrown away. Its stderr shares a stream with the daemon's error, so only
# the last non-blank stderr line is kept (the daemon follows its error with an empty line), and it is printed
# only when the read fails.
#
# CONTAINER_LOG_READ_TIMEOUT_SECS bounds the read (default 60). LUPIN_CONTAINER_LOG_CHECK=skip turns it off.

probe_container_logs() {
    local container="$1"
    local limit="${CONTAINER_LOG_READ_TIMEOUT_SECS:-60}"
    if [ "${LUPIN_CONTAINER_LOG_CHECK:-on}" = "skip" ]; then return 0; fi
    local rc=0 last
    last="$( set -o pipefail; timeout "$limit" docker logs "$container" 2>&1 >/dev/null | awk 'NF { line = $0 } END { print line }' )" || rc=$?
    case "$rc" in
        0)   say_ok "docker logs reads the whole log of ${container}" ;;
        124) say_warn "the log of ${container} was NOT fully checked: reading it took more than ${limit}s"
             remedy "time 'docker logs ${container} >/dev/null' by hand; raise CONTAINER_LOG_READ_TIMEOUT_SECS if it only needs longer" ;;
        *)   say_warn "docker logs cannot read the whole log of ${container} (exit ${rc}): ${last}"
             remedy "follow it with 'docker logs -f --tail 200 ${container}'; a fresh log file needs 'docker compose up -d --force-recreate ${container}' while the server is idle (a restart keeps the old file)" ;;
    esac
    return 0
}
