---
capability: test-suite-per-repo-merge-gates
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.test_suite.job.repo_merge_gates@2d4674ea25
  - cosa.agents.test_suite.job.repo_suite_refusal@e2b3da5cd7
  - cosa.agents.test_suite.repo_gates.RepoGateError@0860372790
  - cosa.agents.test_suite.repo_gates.main@c6f0b617d2
  - cosa.agents.test_suite.repo_gates.run_doclint@e526efad1b
  - cosa.agents.test_suite.repo_gates.run_docstring_presence@1a09aba9b0
  - cosa.agents.test_suite.repo_gates.run_gate@7d698cf0f6
  - cosa.agents.test_suite.repo_gates.run_repo_command@2afb8379d7
  - cosa.agents.test_suite.repo_gates.run_reuse@be3a318a7d
  - cosa.agents.test_suite.repo_gates.summary@8b7365dc63
---
# Per-repo merge gate job

How [[scheduled-test-suite]] runs the merge gates of a registered repository other than Lupin. The request carries `repo`, and optionally `repo_ref` and `repo_base`.

## At submit
- `repo_merge_gates` reads `external repo <name> merge gates`. An unregistered repo raises `ValueError`.
- `repo_suite_refusal` refuses a repo with no gates, or a name that is neither `all` nor one of them.

## Running one gate
- The job runs `src/tests/run-repo-gate.sh` once per gate, which reaches `repo_gates.main`.
- `run_gate` checks the commit out into a worktree under the run folder, runs the gate there and removes the worktree. The live checkout is never measured. It refuses when the repo's `path` key names no folder on this machine, because that path is the one inside the test server.
- `run_doclint` lints the lines changed since the merge base with the code-health linters ([[code-health-commit-gate]]).
- `run_docstring_presence` refuses a new function or class under the source dirs that has no docstring. Blank source dirs refuse the whole gate. The check itself is [[repo-tools-docstring-presence]].
- `run_reuse` runs the reuse merge gate against the repo's own call log.
- `run_repo_command` runs `external repo <name> merge gate command`, with `{base}` replaced by the merge base.

## Results
- `main` exits 0 passed, 1 failed and 3 not checked.
- A gate that checked prints the `summary` block. A `RepoGateError` or other refusal prints the reason and no block, so the job reads it as not executed.

## Don't
- Don't pass `pytest_args` for another repo. They are not forwarded.
