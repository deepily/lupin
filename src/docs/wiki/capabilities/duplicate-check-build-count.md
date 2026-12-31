---
capability: duplicate-check-build-count
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  lupin_mcp.duplicate_check_build_count.client_files@333a78d742, lupin_mcp.duplicate_check_build_count.copy_client@a54121e840, lupin_mcp.duplicate_check_build_count.export_commit@47e2f3d399,
  lupin_mcp.duplicate_check_build_count.is_nested@12a817569f, lupin_mcp.duplicate_check_build_count.judge_version@0fd7a74573, lupin_mcp.duplicate_check_build_count.label@f22bdb81da,
  lupin_mcp.duplicate_check_build_count.live_wiring@9b0b26823b, lupin_mcp.duplicate_check_build_count.main@fa99d2db37, lupin_mcp.duplicate_check_build_count.settle@9d91c57ea4
]
---
# Duplicate count of a finished build

`python -m lupin_mcp.duplicate_check_build_count` counts the duplicate functions in a finished run's client. It uses the judge of [[duplicate-check-judge-and-pipeline]].

## Running it
- `main` needs `--run-dir` and `--cli-path`. With `--commit` (repeatable) and `--repo` it counts saved versions, else the run folder's own client.
- It writes `duplicate-count-<version>.json` per version in the run folder, and refuses when one is already there. Exit 2 means a pass left a function unjudged.
- `export_commit` writes one commit's client folder out. `copy_client` leaves out host files and built output, and copies each page's inline scripts beside it. `client_files` refuses an empty folder.

## How a pair counts
- `judge_version` judges a version three times. A pair of a function and one nested inside it goes to `nested` (`is_nested`) and gets no vote.
- `settle` pools votes over the versions that hold both functions unchanged. A pair counts on more than half of those passes. Test files are settled apart.
- `label` names a definition as `file:line name`.

## Don't
- Don't expect it to switch the model server on. `live_wiring` raises when the embedding server is off; ask maria.
