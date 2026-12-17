---
capability: run-profile
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.run_profile.RunProfileError@5565120950
  - lupin_mcp.run_profile.run_profile_path_from_env@5b9c93b58d
  - lupin_mcp.run_profile.read_run_profile@78d9be9b2d
  - lupin_mcp.run_profile.write_run_profile@752d8973b3
  - lupin_mcp.run_profile.seat_deny_rules@ac0ed63832
  - lupin_mcp.run_profile.seat_claude_args@4c33cbcb37
  - lupin_mcp.run_profile.seat_model@eb479a4204
  - lupin_mcp.run_profile.read_answer_sheet@365cb40131
---
# Run profile

`lupin_mcp.run_profile` reads and applies the one small file that every seat of an experiment run inherits. The spawn path that uses it is on [[mcp-session-spawn-and-reap]].

## The file
- It is a JSON object with `run_id`, `run_tree`, `model`, `deny_rules` and `may_spawn`.
- `read_run_profile` checks it. `run_id` is 1 to 64 letters, digits, dots, dashes or underscores, starting with a letter or digit. `run_tree` is an absolute path to an existing directory. The model and every deny rule are non-blank text. Anything else raises `RunProfileError`, a `ValueError`, naming the file.
- `write_run_profile` writes it once and reads it back. A file already at the path raises `FileExistsError`.
- `run_profile_path_from_env` returns the stripped `LUPIN_RUN_PROFILE`, or None when it is absent or blank.
- It may also hold `model_route`, which is `max` or `vertex`. `vertex` is refused today.
- It may also hold `answer_sheet`, checked by `read_answer_sheet`, which lets the ask tools answer from the run's sheet. The keys are listed in the `run_profile` module docstring, and a measured run must name a freeze point. `src/lupin_mcp/answer_sheet_hook.py` reads it.

## What a seat gets
- `seat_deny_rules` is the profile's rules plus `Agent`, `Task` and `Workflow`, plus the spawn tool when `may_spawn` is false. Each rule appears once.
- `seat_claude_args` returns `--model` and `--settings` with those rules as `permissions.deny`. It does not use `--disallowedTools`, which could swallow the brief.
- `seat_model` returns the profile's model. Asking for another id raises `RunProfileError`; a tier name such as `opus` is not the full id.
