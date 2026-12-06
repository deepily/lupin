---
capability: needset-no-name-check
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_needset.no_name_check.symbol_name@229ad5600d
  - lupin_mcp.reuse_needset.no_name_check.target_names@e5e6112142
  - lupin_mcp.reuse_needset.no_name_check.named@cb266b8c7b
  - lupin_mcp.reuse_needset.no_name_check.read_needs@99665e7165
  - lupin_mcp.reuse_needset.no_name_check.control_need@18548fa713
  - lupin_mcp.reuse_needset.no_name_check.check@ffcc89b6b3
  - lupin_mcp.reuse_needset.no_name_check.main@8537ae7ea4
---
# Need set: the no-name check

Checks a drawn need set after the fact: no need may name its target. The draft step's own leak check is on [[needset-drafting-run]]; this one is independent of it.

## What it checks
- `target_names` gives the plain names of a need's seed and of every key symbol, in lower case.
- `symbol_name` drops a repo prefix such as `lupin-mobile:` and a duplicate suffix such as `#2`.
- `named` reports the names a need's text holds as whole words, case ignored, through `need_writer.name_hits`.
- `read_needs` reads a needs file or an outcomes file through `jsonl_file.read_jsonl`, and skips seeds that gave no need.

## Proving it can fail
- `check` first plants a copy of the first need that names its seed, and that copy must be caught.
- With no needs, or a control that is not caught, the answer is "not checked", never clean.

## Running it
- `python -m lupin_mcp.reuse_needset.no_name_check --needs <file>` exits 0 clean, 1 naming each offending need, 2 not checked.
