#!/bin/bash
# Wraps a dev-database test run in the test-account row check (src/scripts/test_row_growth.py).
#
# Source it, then call `row_growth_begin` once the server is known to be up. It takes a snapshot and sets an
# EXIT trap that deletes the run's test-login tokens and fails the run if other test-account rows are left.
# A runner started by another runner that already began does nothing: the outer one checks.

ROW_GROWTH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"

_row_growth() {
    local python="$ROW_GROWTH_ROOT/.venv/bin/python"
    [ -x "$python" ] || python="python3"
    LUPIN_ROOT="$ROW_GROWTH_ROOT" PYTHONPATH="$ROW_GROWTH_ROOT/src" "$python" "$ROW_GROWTH_ROOT/src/scripts/test_row_growth.py" "$@"
}

_row_growth_end() {
    local run_rc=$?
    local check_rc=0
    _row_growth check "$LUPIN_ROW_GROWTH_FILE" --purge-tokens || check_rc=$?
    rm -f "$LUPIN_ROW_GROWTH_FILE"
    # the tests' own failure wins; otherwise the check decides
    [ "$run_rc" -ne 0 ] && exit "$run_rc"
    exit "$check_rc"
}

row_growth_begin() {
    [ -n "${LUPIN_ROW_GROWTH_FILE:-}" ] && return 0
    LUPIN_ROW_GROWTH_FILE="$(mktemp /tmp/lupin-row-growth.XXXXXX)"
    export LUPIN_ROW_GROWTH_FILE
    local rc=0
    _row_growth snapshot "$LUPIN_ROW_GROWTH_FILE" || rc=$?
    if [ "$rc" -ne 0 ]; then
        rm -f "$LUPIN_ROW_GROWTH_FILE"
        echo "[row-growth] no snapshot, so the tests were not run" >&2
        exit "$rc"
    fi
    trap _row_growth_end EXIT
}
