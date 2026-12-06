---
capability: needset-measure-needs
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_needset.measure_needs.key_outcome@6057a7d151
  - lupin_mcp.reuse_needset.measure_needs.summarize@54b43b1ab1
  - lupin_mcp.reuse_needset.measure_needs.measure@5524f3fb7e
  - lupin_mcp.reuse_needset.measure_needs.main@0c1208940c
---
# Need set: measuring a drawn set

Asks the checker about every need of a drawn set and records where its known answer landed. The question is the one [[needset-loss-trace]] asks, through `loss_trace.check_need`, and the receipt is stored nowhere.

## What a row says
- `key_outcome` reads one receipt. `reached` means a key symbol is on the shortlist. `accepted` means the judge chose reuse or extend for one of them.
- `asked` means a key symbol was sent to the judge at all.
- A different symbol accepted on the same shortlist does not count; only the key does.
- A receipt whose candidate stage failed raises, so it becomes an error row. A failed search is never counted as a miss.
- `summarize` counts needs, reached, accepted and errors.

## Running it
- `measure` appends one row per need and skips a need that already has one, so a stopped run resumes.
- A need whose question raises gets a row with the error, and the run goes on.
- `python -m lupin_mcp.reuse_needset.measure_needs --root <repo> --needs <outcomes .jsonl> --out <rows .jsonl>` prints the counts as JSON.
- The run needs the packed path and the candidate stage on, the same settings the draw used.
