#!/usr/bin/env bash
#
# The code-health pre-commit gate of a repository that Lupin onboarded.
#
# src/scripts/install-git-hooks.sh --target <repo> --chain-dir <lupin>/src/code_health/hooks links
# this file as that repository's pre-commit hook. It lints the staged Dart and Markdown lines with
# Lupin's rule modules (python3 -m code_health.gate). The Lupin checkout is the one this file sits
# in, found from its own real path, the way install-git-hooks.sh finds its tree.
#
# Exit 3 from the gate refuses the commit. Any other non-zero exit gives no verdict: the commit
# goes through and a loud line says nothing was enforced, as Lupin's own chain does for its
# doc-lint gate. Escape hatch: `git commit --no-verify`, with the reason in the commit message.
#
set -uo pipefail

SELF="$( readlink -f "${BASH_SOURCE[0]}" )"
LUPIN="$( cd "$( dirname "$SELF" )/../../.." && pwd )"
repo_root="$( git rev-parse --show-toplevel )"

rc=0
PYTHONPATH="$LUPIN/src" python3 -m code_health.gate --hook pre-commit --repo-root "$repo_root" --lupin-root "$LUPIN" || rc=$?
if [ "$rc" -eq 3 ]; then
    echo "[code-health pre-commit] REFUSED: fix each finding above on a staged line, stage the fix and commit again" >&2
    exit 1
elif [ "$rc" -ne 0 ]; then
    echo "[code-health pre-commit] the gate exited $rc without a verdict, commit ALLOWED: nothing was enforced" >&2
fi
exit 0
