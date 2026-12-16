---
capability: answer-sheet-freeze-points
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.answer_sheet.freeze.freeze_hash@126ce46a6e
  - cosa.agents.answer_sheet.freeze.load_freezes@400826c7ef
  - cosa.agents.answer_sheet.freeze.cut@78ed479fa7
  - cosa.agents.answer_sheet.freeze.verify@50eaebc50a
  - cosa.agents.answer_sheet.freeze.view@308b383199
  - cosa.agents.answer_sheet.boundary.boundary_rows@333855fffc
  - cosa.agents.answer_sheet.boundary.write_boundary@856b2f815c
---
# Answer sheet: freeze points and the boundary file

Named cuts of [[answer-sheet-entries]] that a measured run points at, in `freezes.jsonl`.

## What it does
- `cut` records the entry count, the judge's identity and a hash.
- `freeze_hash` is that hash: a sha256 over the covered entries and the judge's identity.
- `verify` recomputes the hash from the stored sheet. `view` returns what a run sees at a freeze point.
- Mode `cumulative`, the default, gives every entry in force. Mode `only` gives Answers added since the previous cut.
- Mode `only` also gives every Never and Ask me in force.
- `write_boundary` rebuilds `boundary.json` whole. `boundary_rows` lists what each cut added and replaced, and judge changes.

## Don't
- Don't type either file by hand.

## Invariants
- `load_freezes` refuses names out of order.
- `cut` refuses an empty judge identity, and a cut where neither entry count nor judge changed.
- `verify` refuses a sheet shorter than the cut, or one whose covered entries changed.
