---
capability: fix-shared-primitives
pin_algorithm: py3.13.xaad549/ts5.9.3
pins:
  - cosa.agents.shared.fix_executor.FixExecutor@5dcfbbea82
  - cosa.agents.shared.fix_executor.FixExecutor.execute_fix@4a060ae1d4
  - cosa.agents.shared.fix_executor.register_fix_prompts@1eec1c5893
  - cosa.agents.shared.git_strategist.GitStrategist.resolve_trust_level@c28192e0a2
  - cosa.agents.shared.git_strategist.GitStrategist.commit_and_pr_single@736ee613a2
  - cosa.agents.shared.git_strategist.GitStrategist.commit_and_pr_multi@2faed2d084
  - cosa.agents.shared.plan_writer.PlanWriter.write_plan@7642a07cc3
  - cosa.agents.shared.report_writer.ReportWriter.write@a665de39e7
  - cosa.agents.shared.tool_use_summary.summarize_tool_use@dd0edceb77
---
# Shared fix primitives

Both [[fix-expediter-bfe]] and [[fix-expediter-tfe]] use these: a coder and tester retry loop (`FixExecutor`), a git step (`GitStrategist`), and two writers for plan and report files. The `worktree_*` modules in the same package are not covered here.

## FixExecutor
- `execute_fix` returns a result and the list of changed files. The caller keeps the state machine, the plan update and the completion notice, and passes in the coder and tester callbacks.
- Agent prompts are looked up by key. `register_fix_prompts` stores a bundle under a key, and the two agents register `bfe` and `tfe`.
- A coder that returns nothing is a failure. Otherwise the tester checks the fix up to `max_fix_attempts` times. A failed check before the last re-delegates to the coder with the tester's output; a pass ends the loop as success.
- Failing the last check auto-rejects the fix: no operator is asked, and the tail of the tester output goes into the result.
- A `SafetyGuard` is built per call: iteration limit ten times `max_fix_attempts`, failure limit `max_fix_attempts + 1`, and the wall-clock budget as its timeout.

## The runtime brake
- Every coder and tester call runs under `asyncio.wait_for` with the wall-clock budget. When it runs out, `BFETimeoutError` is raised.
- `execute_fix` re-raises that error instead of turning it into a result, so the job fails and its pool slot is freed.
- Any other error comes back as a failed result; a safety-limit error also sends an urgent notification.

## GitStrategist
- `resolve_trust_level` returns 1 when the proxy is missing or anything goes wrong; otherwise it returns the level read from the proxy's trust tracker. Given `fix_text`, the level is that of the text's category. Shadow mode or a refusing circuit breaker gives 1, and only active mode goes above 2.
- Below level 3, the commits stay on the current branch (`commit_only`). At 3 and above, `commit_and_pr_single` makes a fix branch. Its `push_enabled` flag is false unless the caller passes it. With it false the fix is committed on the branch and nothing is pushed. No pull request opens, the original branch is restored and `error` names the INI key. With it true it commits and pushes, then opens a pull request through `gh`, and after any PR failure the result is `branch_only`.
- `commit_and_pr_single` makes one commit. `commit_and_pr_multi` is what TFE uses: one commit per cluster, and a pull request only at level 3 and above after a successful push. It pushes with `GitOps.push_branch`, only when `push_enabled` is true. Otherwise it returns `commit_only` with `error` set, restores the original branch and opens no pull request.
- Both return a dict with an `error` field instead of raising.

## Plan and report files
- `summarize_tool_use` turns a Coder tool call into its `Coder:` progress line: the Bash command, file path or search pattern, cut to 100 characters.
- `PlanWriter.write_plan` writes under `io/swe-team/plans/<user email>/`, named `<date>-<slug>-plan.md`.
- `ReportWriter.write` writes under `io/swe-team/reports/<user email>/`. The name carries the configured zone's abbreviation at write time, so it follows daylight saving. A missing or invalid `app timezone` key raises when the writer is built.
