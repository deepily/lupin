---
capability: duplicate-check-judge-and-pipeline
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.duplicate_check.judge.MaxPlanBackend@5cd98e2615
  - cosa.repo.duplicate_check.judge.WorkServerBackend@b57813f170
  - cosa.repo.duplicate_check.judge.build_prompt@929dcbf40c
  - cosa.repo.duplicate_check.judge.judge_run@162b147316
  - cosa.repo.duplicate_check.judge.ledger_binding@176c22d9f9
  - cosa.repo.duplicate_check.judge.parse_reply@a4690fda14
  - cosa.repo.duplicate_check.judge.rehomed@a72f056b88
  - cosa.repo.duplicate_check.judge.prompt_parts@a14ac429b6
  - cosa.repo.duplicate_check.pipeline.judge_all@e6033ff7f1
  - cosa.repo.duplicate_check.score_run.aggregate_runs@3ebf5a13a3
  - cosa.repo.duplicate_check.score_run.main@a728498f59
  - cosa.repo.duplicate_check.score_run.score_run@cd812d42a2
  - cosa.repo.duplicate_check.smoke.TimedBackend@46a5b65411
  - cosa.repo.duplicate_check.smoke.build_record@c7117c421c
  - cosa.repo.duplicate_check.smoke.percentile@eb31d21753
  - cosa.repo.duplicate_check.smoke.write_record@1932406a34
  - cosa.repo.duplicate_check.smoke.configure_cli@7e271974b4
  - cosa.repo.duplicate_check.judge.AgyBackend@fb41210ed0
  - cosa.repo.duplicate_check.judge.backend_for@79ef34a32a
---
# Duplicate checker: judge and scoring
The judge makes one blind, ledgered model call per new definition and rules on each of its candidates.
- `build_prompt` builds the system and user prompts, with random-suffix tags around every block. `prompt_parts` returns the three texts behind the prompt version.
- `parse_reply` parses a reply strictly into one verdict per label. `judge_run` judges each definition once and resumes from the ledger. A finished ruling read back from the ledger goes through `rehomed` first. With no call under the run's model, `ledger_reuse.lookup` answers from a saved ruling of any model. Each row names its judge in `model`, and a reused row adds `reused_from_model`. A model call that raises `ModelCallError` leaves its definition unjudged as `JUDGE_CALL_FAILED`, is not ledgered, and the other definitions go on.
- `rehomed( value, records )` points a ledgered ruling's candidates at the definitions the run holds now. The ledger key holds the candidates' text, not their ids, and an id carries its origin. So a function a daily run ruled on as `server` has a different id in the baseline run, where it is new. Each ruling is found by `ledger_reuse.placed`. A saved ruling that names no candidate of the run is never dropped: `rehomed` returns nothing and the definition is asked again. One exception is an older ruling with no hashes, when it and one candidate are all that is left. A value with no `rulings` comes back unchanged.
- `ledger_binding` names what a ledger is bound to, so another binary or server is refused.
- `MaxPlanBackend` uses bounded Claude Code, which has no temperature setting. `WorkServerBackend` uses Rick's work server and passes temperature 0.
- `AgyBackend` sends the same prompts through agy and pins the binary when built. A call after the process left the agy transport raises `RuntimeError`. `models` maps the model id a caller asks for to the name agy knows it by. Each call goes out under the mapped name, and `server_label` adds the names. Before pinning, it checks each mapped name against `agy models`. A missing name raises `ValueError` naming the setting and agy's list, and nothing is pinned. When that check fails, or the list cannot be read, it asks agy for its version first. A reply shaped like a version that is not on the known list raises the transport's unknown-version refusal instead ([[doc-lint-model-transport]]). That is because a new agy can change the list itself. `backend_for` passes `models` on to `AgyBackend`. `backend_for( transport )` returns `MaxPlanBackend` for `claude`, `AgyBackend` for `agy`, and raises `ValueError` otherwise.
- With `skip_breaching`, `judge_run` and `judge_all` leave a definition with a scrub token unjudged as `BLINDNESS_BREACH`. They also leave out a candidate that carries one. The cap is tested before a definition is blinded and before each prompt is built. The daily check sets it, and also sets `redact_tools` in the wiring for `judge_all`. A definition naming `check_exists` is then judged with the name replaced by `TOOLNAME`, and no longer stops the run.
- The wiring may hold `same_language_only`, the repo's setting, which `judge_all` passes to the candidate stage; without it a candidate may be in another language ([[duplicate-check-candidates]]).
- `judge_all` drops server definitions that carry a scrub token, then embeds the pool, picks each definition's candidates and judges them once. It gives up the model server after the embeddings, even when they fail, because the judge needs no GPU ([[repo-tools-model-server-power]]). `breaching_ids` finds those definitions and returns only their sorted ids, with no count. `judge_all` returns the count and ids under `dropped`. The scorer and the proof both call `judge_all`.
- `score_run` scores one run's client and reports the dropped definitions as `dropped_from_pool`. `aggregate_runs` hands the reports to the named unscorable-run policy and refuses when none is named.
- `main` scores the run directory named on the command line and writes its report there.
- `TimedBackend` wraps a backend and times each call. `build_record` and `write_record` keep the live smoke record, with each rate as an unreduced fraction string. `percentile` is nearest-rank.
- `configure_cli` in `smoke.py` points later model calls at a named Claude Code binary. It returns the first line of the binary's version output, which `ledger_binding` takes, and raises `ValueError` for a path that is not an executable file.
