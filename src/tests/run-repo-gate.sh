#!/bin/bash
# Runs one merge gate of an onboarded repository in a detached copy, for the :8000 per-repo test-suite job.
#
# Usage:
#   run-repo-gate.sh --repo NAME --gate GATE --run-dir DIR [--ref COMMIT] [--base BRANCH]
#
# GATE is one entry of the menu doclint, reuse, repo-command, docstring-presence, and must be listed in the key
# `external repo NAME merge gates`. The commit is checked out into DIR/copy as a detached worktree of the
# repo's checkout (`external repo NAME path`), the gate runs there, and the worktree is removed. The reuse
# gate writes refusals.jsonl to DIR, never to the repo's data folder.
#
# Exit codes: 0 passed, 1 failed, 3 could not check (no interpreter, a gate not listed, an unknown commit,
# no merge base). A run that could not check prints no summary block, so TestSuiteJob reads it as not
# executed, never as passed.
#
# Called by TestSuiteJob when the job's repo is not lupin. Module: src/cosa/agents/test_suite/repo_gates.py.

set -uo pipefail

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
PROJECT_ROOT="$( cd "$SCRIPT_DIR/../.." && pwd )"
cd "$PROJECT_ROOT" || exit 3

export LUPIN_ROOT="$PROJECT_ROOT"
export PYTHONPATH="$PROJECT_ROOT/src"

source "$PROJECT_ROOT/src/scripts/lib/resolve-venv-pytest.sh"
resolve_venv_python || exit $?

"$VENV_PYTHON" -m cosa.agents.test_suite.repo_gates "$@"
RC=$?

if [ "$RC" -ne 0 ] && [ "$RC" -ne 1 ] && [ "$RC" -ne 3 ]; then
    echo "REFUSING: the repo gate exited $RC, which is not a gate result. Nothing was checked."
    exit 3
fi
exit "$RC"
