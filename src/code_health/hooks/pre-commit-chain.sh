#!/usr/bin/env bash
#
# The code-health pre-commit gate of a repository that Lupin onboarded.
#
# src/scripts/install-git-hooks.sh --target <repo> --chain-dir <lupin>/src/code_health/hooks links
# this file as that repository's pre-commit hook. It lints the staged Dart, Markdown and Python
# docstring lines with Lupin's rule modules, and refuses a new Python definition with no docstring
# (python3 -m code_health.gate). The Lupin checkout is the one this file sits
# in, found from its own real path, the way install-git-hooks.sh finds its tree.
#
# The interpreter is the first of these that can load the gate: the Lupin checkout's .venv, the
# voice tools venv install-cosa-voice.sh builds, then python3 on PATH.
#
# The commit passes only on exit 0. Exit 3 means findings. Any other exit, or no interpreter that
# can load the gate, means nothing was checked, and the commit is refused too. Escape hatch:
# `git commit --no-verify`, with the reason in the commit message.
#
set -uo pipefail

SELF="$( readlink -f "${BASH_SOURCE[0]}" )"
LUPIN="$( cd "$( dirname "$SELF" )/../../.." && pwd )"
repo_root="$( git rev-parse --show-toplevel )"

python=""
tried=""
for candidate in "$LUPIN/.venv/bin/python" "${HOME:-}/.venv-lupin-mcp/bin/python" "$( command -v python3 )"; do
    [ -x "$candidate" ] || continue
    # cosa.utils.util is imported late by the gate, so it is named here
    if why="$( PYTHONPATH="$LUPIN/src" "$candidate" -c 'import code_health.gate, cosa.utils.util' 2>&1 )"; then
        python="$candidate"
        break
    fi
    tried="$tried
  $candidate: ${why##*$'\n'}"
done
if [ -z "$python" ]; then
    echo "[code-health pre-commit] REFUSED: nothing was checked, because no Python here can load the gate.${tried:- No Python was found.}" >&2
    echo "[code-health pre-commit] fix: run $LUPIN/src/scripts/install-cosa-voice.sh, then commit again" >&2
    exit 1
fi

rc=0
PYTHONPATH="$LUPIN/src" "$python" -m code_health.gate --hook pre-commit --repo-root "$repo_root" --lupin-root "$LUPIN" || rc=$?
if [ "$rc" -eq 3 ]; then
    echo "[code-health pre-commit] REFUSED: fix each finding above on a staged line, stage the fix and commit again" >&2
    exit 1
elif [ "$rc" -ne 0 ]; then
    echo "[code-health pre-commit] REFUSED: nothing was checked, because the gate exited $rc under $python. Fix the cause printed above, then commit again" >&2
    exit 1
fi
exit 0
