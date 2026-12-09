#!/bin/bash
# Report a running container that no longer matches its compose files (row 65cf5aec, item 5).
#
# `docker restart` reuses a container, so a changed mount, tmpfs or environment value waits for a recreate.
# compose_drift_probe.py makes the comparison; this file only reads its answer for the two preflights.

# Requires:
#   - $1 = a container name; LUPIN_DRIFT_PROBE may name a stand-in probe (tests)
# Ensures:
#   - sets DRIFT_STATE to SAME, MOUNTS, ENV or UNKNOWN, DRIFT_DETAIL to the probe's own words on one line,
#     and DRIFT_RECREATE to the recreate command, quoted for a shell (empty when the probe printed none)
#   - a probe refused a file with "permission denied" is run once more under `sudo -n`
#   - always returns 0
compose_drift_reading() {
    local script out rc=0 line words="" args=() as_root=""
    script="${LUPIN_DRIFT_PROBE:-$( dirname "${BASH_SOURCE[0]}" )/../compose_drift_probe.py}"
    out="$( python3 "$script" "$1" 2>&1 )" || rc=$?
    # The VM keeps its env file readable by root only, and its deploy runs compose under sudo.
    if [ "$rc" -eq 20 ] && [[ "$out" == *"permission denied"* ]]; then
        as_root="sudo "; rc=0
        out="$( sudo -n python3 "$script" "$1" 2>&1 )" || rc=$?
    fi
    while IFS= read -r line; do
        case "$line" in
            RECREATE_ARG=*) args+=( "${line#RECREATE_ARG=}" ) ;;
            *)              words+="${words:+ }${line#"${line%%[![:space:]]*}"}" ;;
        esac
    done <<< "$out"
    case $rc in
        0)  DRIFT_STATE="SAME" ;;
        10) DRIFT_STATE="MOUNTS" ;;
        11) DRIFT_STATE="ENV" ;;
        *)  DRIFT_STATE="UNKNOWN" ;;
    esac
    # With no verdict line the output is some other program's error, which is never repeated.
    if [ "$DRIFT_STATE" = "UNKNOWN" ] && [[ "$out" != *"compose drift:"* ]]; then
        words="the probe gave no verdict (exit $rc)"
        [ -z "$as_root" ] || words="only root can read what compose needs, and sudo -n would not run the probe (exit $rc)"
    fi
    DRIFT_DETAIL="${words:0:400}"
    DRIFT_RECREATE=""
    if [ "${#args[@]}" -gt 0 ]; then printf -v DRIFT_RECREATE '%q ' "${args[@]}"; DRIFT_RECREATE="$as_root${DRIFT_RECREATE% }"; fi
    return 0
}

# The dev test preflight's form: say_ok, say_fail, say_warn and remedy come from the caller.
# A mount difference fails; an environment one only warns, because compose reads ${VAR} from the caller's shell.
probe_compose_drift() {
    compose_drift_reading "$1"
    case "$DRIFT_STATE" in
        SAME)   say_ok "$1 matches its compose files" ;;
        MOUNTS) say_fail "$1 differs from its compose files: $DRIFT_DETAIL"; remedy "$DRIFT_RECREATE" ;;
        ENV)    say_warn "$1 differs from its compose files in its environment (this shell's exports can cause it): $DRIFT_DETAIL"; remedy "$DRIFT_RECREATE" ;;
        *)      say_warn "could not compare $1 with its compose files: $DRIFT_DETAIL" ;;
    esac
}
