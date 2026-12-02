---
capability: rest-services-task-refs-personas-and-ratio-gate
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.task_store_rules.classify_task_ref@dc1fc8e4e4
  - cosa.rest.task_store_rules.hyphenate_compact_prefix@8012462ec6
  - cosa.rest.task_store_rules.persona_from_created_by@68ec6b654f
  - cosa.rest.task_store_rules.filer_created_by@207b946a90
  - cosa.rest.task_store_rules.creator_refusal@fab3afcf26
  - cosa.rest.task_store_rules.session_id_from_created_by@d8886f669b
  - cosa.rest.task_store_rules.build_persona_advisory@f52c483918
  - cosa.rest.task_store_rules.epic_key_advisory@3932f0fdbb
  - cosa.rest.task_store_rules.ratio_gate_advisory@63dbe4cf4c
  - cosa.rest.task_store_rules.ratio_gate_reading@f237204a37
  - cosa.rest.task_store_rules.ratio_gate_headroom@4b47556cb2
  - cosa.rest.task_store_rules.ratio_gate_close_needed@aa7855016e
  - cosa.rest.task_store_rules.ratio_loop_headroom@ba98c22985
---
# Task refs, persona fields and the ratio gate

Helpers in `task_store_rules` for naming a row, naming its owner, and limiting how fast new rows arrive. `ratio_gate_advisory` with `allow_below=None` reads the live threshold, and `build_persona_advisory` with `known_keys=None` reads the roster from config. See [[task-store]].

## What it does
- `classify_task_ref( ref )` returns `( "full", UUID )`, `( "prefix", lowercase hex )` for 4 or more hex characters, or `( "invalid", None )`. Hyphens are allowed in a prefix. Junk is never a prefix, so caller text never builds a `LIKE` pattern.
- `hyphenate_compact_prefix` puts the 8-4-4-4-12 hyphens back so a compact prefix matches stored ids. Both prefix lookups share it.
- `persona_from_created_by( created_by )` first drops a trailing bracketed note. Then it strips a trailing 6 or more hex session id from `"<persona> <sid>"` and canonicalizes the rest. `session_id_from_created_by` returns that tail or `None`.
- `filer_created_by( persona, tool )` returns `"<persona key> (<tool>)"` for a row a tool files on a persona's behalf. It raises `ValueError` for a blank persona or a tool name that is blank or holds a bracket.
- `creator_refusal( created_by )` is `None` for a seat's `"<name> <session id>"`, or for a creator on the roster or among the approvers. Otherwise it returns a refusal text. It never raises.
- `build_persona_advisory( owner, manager, known_keys )` returns `( advisory, marker )` for off-roster persona fields, or `( None, None )`. It never rejects.
- `epic_key_advisory( correlation_key )` is `None` for an `epic:` or `cc-task:` key and otherwise names `epic:unassigned` as a legal answer.
- `ratio_gate_advisory( created, closed, priority, correlation_key, allow_below, petition, free_creates )` returns a refusal string or `None`. A P0 priority and a `cc-task:` key return `None` before any arithmetic. A zero threshold then refuses everything. Otherwise a create is admitted while `created < free_creates` (default 0). The router passes the live setting. `ratio_gate_reading` is the log line for a permit, with `n/a` when nothing is closed. It names `free_creates` when above 0.
- `ratio_gate_headroom` counts how many more ordinary creates the gate admits, and `ratio_gate_close_needed` how many closures it needs. Both ask the gate rather than repeating its rule.
- `ratio_loop_headroom` is the gate headroom minus one, and `None` when the gate headroom is 0 or `None`. An empty window never reads 0: with free creates N above 1 it is N - 1, otherwise `None`. All three counting helpers take `free_creates`.

## Don't
- Don't pass `allow_below=None` from new code; the router passes the live threshold so gate and endpoint agree.
- Don't "fix" the one-less loop headroom. It is a ruling.

## Invariants
- The gate judges each create against the counts before it lands, so the create that reaches the threshold is admitted.
