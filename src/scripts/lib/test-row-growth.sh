#!/bin/bash
# Wraps a dev-database test run in the test-account row check (src/scripts/test_row_growth.py).
#
# Source it, then call `row_growth_begin` once the server is known to be up. It takes the run lock, takes a
# snapshot, and sets an EXIT trap that deletes the run's test-login tokens, fails the run if other test-account
# rows are left, and releases the lock. Only one such run uses the development database at a time: a second one
# waits, then exits 4 naming the holder.
# A runner started by another runner that already began does nothing: the outer one checks.

ROW_GROWTH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"

_row_growth_python() {
    local python="$ROW_GROWTH_ROOT/.venv/bin/python"
    [ -x "$python" ] || python="python3"
    echo "$python"
}

_row_growth() {
    local python
    python="$(_row_growth_python)"
    LUPIN_ROOT="$ROW_GROWTH_ROOT" PYTHONPATH="$ROW_GROWTH_ROOT/src" "$python" "$ROW_GROWTH_ROOT/src/scripts/test_row_growth.py" "$@"
}

_row_growth_end() {
    local run_rc=$?
    local check_rc=0
    if ! kill -0 "$ROW_GROWTH_HOLDER" 2>/dev/null; then
        echo "[row-growth] WARNING: the process holding the run lock ended during the run. Another run may have" >&2
        echo "[row-growth] WARNING: used the database at the same time, so the result below may count its rows." >&2
    fi
    _row_growth check "$LUPIN_ROW_GROWTH_FILE" --purge-tokens || check_rc=$?
    rm -f "$LUPIN_ROW_GROWTH_FILE"
    _row_growth_release
    # the tests' own failure wins; otherwise the check decides
    [ "$run_rc" -ne 0 ] && exit "$run_rc"
    exit "$check_rc"
}

_row_growth_release() {
    kill "$ROW_GROWTH_HOLDER" 2>/dev/null || true
    wait "$ROW_GROWTH_HOLDER" 2>/dev/null || true
}

# Starts the process that holds the lock, and returns once it does. It ends by itself if this shell dies.
_row_growth_lock() {
    local ready rc=0
    ready="$(mktemp /tmp/lupin-row-growth-lock.XXXXXX)"
    LUPIN_ROOT="$ROW_GROWTH_ROOT" PYTHONPATH="$ROW_GROWTH_ROOT/src" "$(_row_growth_python)" \
        "$ROW_GROWTH_ROOT/src/scripts/test_row_growth.py" hold "$ready" --owner-pid "$$" &
    ROW_GROWTH_HOLDER=$!
    while [ ! -s "$ready" ] && kill -0 "$ROW_GROWTH_HOLDER" 2>/dev/null; do sleep 0.2; done
    if [ ! -s "$ready" ]; then
        wait "$ROW_GROWTH_HOLDER" || rc=$?
        rm -f "$ready"
        echo "[row-growth] no run lock, so the tests were not run" >&2
        [ "$rc" -ne 0 ] || rc=3
        exit "$rc"
    fi
    rm -f "$ready"
}

row_growth_begin() {
    [ -n "${LUPIN_ROW_GROWTH_FILE:-}" ] && return 0
    _row_growth_lock
    LUPIN_ROW_GROWTH_FILE="$(mktemp /tmp/lupin-row-growth.XXXXXX)"
    export LUPIN_ROW_GROWTH_FILE
    local rc=0
    _row_growth snapshot "$LUPIN_ROW_GROWTH_FILE" || rc=$?
    if [ "$rc" -ne 0 ]; then
        rm -f "$LUPIN_ROW_GROWTH_FILE"
        _row_growth_release
        echo "[row-growth] no snapshot, so the tests were not run" >&2
        exit "$rc"
    fi
    trap _row_growth_end EXIT
}
