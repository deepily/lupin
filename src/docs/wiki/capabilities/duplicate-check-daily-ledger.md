---
capability: duplicate-check-daily-ledger
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.duplicate_check.proof.proof_cli.daily_ledger@d6cba5c36e
  - cosa.repo.duplicate_check.proof.proof_cli.StampedLedger@d6ba7f9b93
  - cosa.repo.duplicate_check.proof.proof_cli.StampedLedger.settle@c772455ccd
  - cosa.repo.duplicate_check.ledger_merge.version_of@d501e12ccc
  - cosa.repo.duplicate_check.ledger_merge.rotated_files@3e82e2cd50
  - cosa.repo.duplicate_check.ledger_merge.strip_version@470f6f3b4e
  - cosa.repo.duplicate_check.ledger_merge.merge_rotated@e262738bf3
  - cosa.repo.duplicate_check.ledger_reuse.saved_rulings@eca173b739
  - cosa.repo.duplicate_check.ledger_reuse.lookup@27208ee8d8
  - cosa.repo.duplicate_check.ledger_reuse.content_hash@b3d4677e72
  - cosa.repo.duplicate_check.ledger_reuse.placed@ae715832d7
---
# Duplicate-check daily ledger

The judge ledger of the daily and baseline runs. It keeps every ruling when Claude Code updates itself, so an update does not make the job judge again what it already judged. It sits beside [[duplicate-check-daily-run]] and [[duplicate-check-proof-command]].

## What it does
- `daily_ledger` opens `judge-ledger.jsonl` in the daily folder and returns a `StampedLedger`. The ledger is bound to the Claude Code path, the backend and the server, with no Claude Code version in the binding. An agy server label carries agy's version, which `settle` ignores when it compares.
- `StampedLedger` writes each new ruling with a `cli` field holding the version that wrote it. A binding line is written as it is.
- `settle` accepts a recorded binding that differs only in the Claude Code or agy version. It appends the new binding as the newest one and keeps every ruling, so an agy update loses none. A ledger with no rulings may also differ in the server, which gets the same append. Any other difference, or rulings with no binding, raises `LedgerBindingError`. Nothing is renamed or rewritten.
- A ruling is read back when its key matches. The key holds the definition and candidate hashes, the prompt version, the model id and the slot, and never the version.

## Rescuing rulings of another model
- `rotated_files( folder, closed_before=None )` lists the rotated ledgers, oldest version first. With a date it lists only those last changed before it, which the drift report's backlog rate uses.
- `merge_rotated` copies the rulings of every rotated ledger into the live one. A dry run writes nothing. A key keeps its model id and gets a `cli` stamp from its file. The newest version wins a clash. A rotated file is never changed. A file bound to another binary, backend or server is refused before any copy.
- `saved_rulings` indexes a ledger by definition. `lookup` answers from it. It returns the whole ruling when the candidates' text is the same. Otherwise it builds one verdict per candidate, when each has exactly one.
- `placed` finds the candidate each saved ruling names. It tries the id, then `content_hash` of name and text, then the text alone.
- A reused ruling is never written to the ledger. Each carries the `model` that ruled it, and the run's rows and manifest line name it as `reused_from_model`.

## Don't
- Don't use it for the proof. `proof_ledger` keeps the version in the binding so a measured run never mixes binaries.
- Don't expect the exact key to match across models: the model id is in the key. The reuse lookup below is what lets a Fable ruling answer an Opus run.
- Don't look for `ledger_rotated` in a run file: no ledger is renamed aside any more.
