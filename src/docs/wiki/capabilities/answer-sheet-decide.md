---
capability: answer-sheet-decide
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.answer_sheet.decide.sheet_view@dec676129f
  - cosa.agents.answer_sheet.decide.recommended@6052f4a231
  - cosa.agents.answer_sheet.decide.fallback_decision@0739e3ffe4
  - cosa.agents.answer_sheet.decide.decide@d3d446921d
---
# Answer sheet: deciding a reply

`decide` settles one ask with no person: a refusal, a sheet answer, the recommendation, or no default.

## What it does
- A guarded ask ([[answer-sheet-guard]]) is refused whole.
- Once qualified, the judge's risk check also refuses an ask, and withholds a free-text answer it holds.
- `fallback_decision` runs that check too when it is given the run's settings.
- An unqualified judge is not called; `fallback_decision` then takes each recommendation.
- `sheet_view` gives the profile's freeze point, or every entry in force for a learning run with none.
- It refuses a measured run with no freeze point, and a freeze point cut for another judge.
- An unsettled question takes the recommendation. With none, the seat is told to be conservative and record why.
- `recommended` reads marked labels, then a batch default, then text for yes/no and open questions, then the judge.
- The judge's reading is not used for multiple choice. Negated, hedged or double text advice gives none.

## Invariants
- A recommendation a never forbids is not taken. An open question a never covers gets no answer.
- A choice takes a sheet answer only if an unforbidden offered option does what it says.
- A sheet or recommended answer the guard holds becomes the conservative reply.
- A question matching an Ask me gets no sheet answer. A single choice needs exactly one fitting option.
