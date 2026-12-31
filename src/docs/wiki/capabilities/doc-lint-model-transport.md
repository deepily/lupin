---
capability: doc-lint-model-transport
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.doc_lint.model_transport.record_calls@adaa91ee5d
  - cosa.repo.doc_lint.model_transport.complete_sync@c14764cdab
  - cosa.repo.doc_lint.model_transport.ModelCallError@0f1f3577ec
  - cosa.repo.doc_lint.model_transport.ModelUnavailableError@1d6e243d03
  - cosa.repo.doc_lint.model_transport.ModelWaitCutShort@7161eda0f1
  - cosa.repo.doc_lint.model_transport.CallBudgetExceeded@6b52d392dc
  - cosa.repo.doc_lint.model_transport.set_budget@55de940d26
  - cosa.repo.doc_lint.model_transport.calls_used@ce25b51c2f
  - cosa.repo.doc_lint.model_transport.budget_summary@c8c307fe14
  - cosa.repo.doc_lint.model_transport.configure@f26fb8ef9e
  - cosa.repo.doc_lint.model_transport.configure_agy@26b605b293
  - cosa.repo.doc_lint.model_transport.unknown_agy_version_refusal@119a4071e3
  - cosa.repo.doc_lint.model_transport.configure_claude@f3391f6174
  - cosa.repo.doc_lint.model_transport.agy_usage_summary@bafbf1693f
  - cosa.repo.doc_lint.model_transport.cli_version@cb9666da1d
  - cosa.repo.doc_lint.model_transport.prompt_version@882beeb7a9
  - cosa.repo.doc_lint.model_transport.new_suffix@fac8d819cc
  - cosa.repo.doc_lint.model_transport.wrap@57a3b9746a
  - cosa.repo.doc_lint.model_transport.ModelRateLimited@eee129bf08
  - cosa.repo.doc_lint.model_transport.claude_usage_summary@7f54a7e8f3
  - cosa.repo.doc_lint.model_transport.complete@d7623d7d89
  - cosa.repo.doc_lint.model_transport.blocking_ask@304b1154b9
  - cosa.repo.doc_lint.model_transport.limit_reply@9876942988
  - cosa.repo.doc_lint.model_transport.ModelCallTimeout@21bbb2abbb
  - cosa.repo.doc_lint.model_transport.kill_tagged_processes@8bbd995ce6
  - cosa.repo.doc_lint.model_transport.load_claude_sdk@05db1f71da
---
# Doc-lint model transport
The one door the judge harness uses to reach a Claude model, through bounded Claude Code or through agy. It sits under [[doc-lint-claim-judge]] and the other judges.

## Calling
- The Claude SDK is imported on the first Claude call (`load_claude_sdk`), never at load, so a host with agy and no SDK can call agy. `complete` sends one prompt and returns the stripped text, never empty. Tools are disabled, so the model can only write text. An empty model id raises `ValueError`. `blocking_ask( model, call=None, **options )` builds `ask( system, user )`, which runs one `complete` call to the end. Call it only outside a running event loop. `complete_sync( model, system_prompt, user_prompt, **options )` is for synchronous code that may sit inside a running loop. It runs `complete` on a worker thread with a loop of its own and returns its text, raising whatever `complete` raises. A Claude Code call carries a random tag in its environment. A call that times out, raises or ends in an error result has every process with that tag killed, so it leaves no child behind. `kill_tagged_processes( tag )` does the killing. It sends SIGKILL to each process of this user, other than the caller, that holds the tag. It skips any it cannot read and returns the sorted pids. `record_calls` collects the stage and seconds of each finished call in its block, and blocks nest. A failed call is not recorded. `new_suffix` returns a random tag suffix that occurs in none of the given texts, and `wrap` puts a body between tags named with it. `prompt_version` derives a name and ten hex digits from the prompt's text and code.
## Choosing the path
- `configure` picks the Claude Code binary and working directory for later calls. `cli_version` returns the first line of that binary's `--version`, or `None` for the SDK's own. `configure_agy` sends later calls through agy, pinned to the binary on disk, and returns the ledger binding. It raises `ValueError` for an unusable binary or a version outside `KNOWN_AGY_VERSIONS`. `unknown_agy_version_refusal( agy_bin, version )` words that second refusal. It returns `None` for a listed version. Otherwise it returns one line that opens with the fixed tag `[AGY-UNKNOWN-VERSION]`. That line names the binary, the version, the known versions and the three steps that accept a new one. So after agy updates itself, a log search for the tag finds the cause and the fix. `configure_claude` returns to Claude Code and forgets the pin. `agy_usage_summary` returns a copy of the tokens agy reported, per model. `claude_usage_summary` does the same for Claude Code: calls, token counts and `cost_usd`, a notional list-price figure, not a charge.
## Budget
- `set_budget` caps calls per model id, counted from a ledger file that outlives the process. `calls_used` counts the ledger lines for a model, and `budget_summary` returns used and cap per capped model. A call over the cap raises `CallBudgetExceeded` before any model is contacted. It is not a `ModelCallError`, so a caller that retries must not retry past it. `ModelCallError` is a call that returned nothing usable. `ModelCallTimeout` is the one that ran past its time limit, after its tagged processes were killed. `ModelUnavailableError` is a service that stayed unavailable. `ModelWaitCutShort` is a wait ended by a stop. `ModelLoginExpired` is a call whose error result carries a login marker; only a person's `/login` fixes it, and `complete` raises it before the limit check. `ModelRateLimited` is a refusal for a rate or usage limit; a caller that sees it stops calling for a while. `limit_reply` reads an error result: subtype `success` without a failure marker, a named reset time or a wording marker is a limit.
