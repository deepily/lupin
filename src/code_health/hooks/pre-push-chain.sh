#!/usr/bin/env bash
#
# The code-health pre-push hook of a repository that Lupin onboarded: no gate yet.
#
# Rick's ruling on the merge gate (row ce8f9607) puts the full gate before a PR to main in a
# :8000 job that runs the repository's own gate list. That job is step 3c of the plan and is not
# built. This hook says so on every push, so "no gate" is never read as "passed".
#
echo "[code-health pre-push] no pre-push gate for this repository yet; the pre-PR gate is the :8000 per-repo job (plan step 3c, not built)" >&2
exit 0
