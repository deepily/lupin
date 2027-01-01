---
capability: reuse-run-harness-plain-workflows
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.plain_workflows.sentences@51ec06d470
  - lupin_mcp.reuse_harness.plain_workflows.without_sentences@e509b7f468
  - lupin_mcp.reuse_harness.plain_workflows.without_tools@55013d446f
  - lupin_mcp.reuse_harness.plain_workflows.copy@4b2ae5f137
  - lupin_mcp.reuse_harness.seat_fleet.seat_environment@75cc5f807c
  - lupin_mcp.duplicate_check_build_count.refuse_a_named_label@4c1935f9ab
---
# Reuse run harness: the crew arm's copy of the review workflows

The review workflow files name the reuse tools, which the crew arm denies. That arm's seats read a copy without them. The run itself is in [[reuse-run-harness]], and the seats in [[reuse-run-harness-seat-fleet]].

## How it works
- `seat_environment` gives a seat and its crew their variables. A run that may spawn and is denied every reuse surface gets `PLANNING_IS_PROMPTING_ROOT` pointed at a copy in its run folder. Every other arm reads the original folder.
- `copy` writes that folder. `without_tools` rewrites each markdown file, and `without_sentences` drops the naming sentences of a block, found with `sentences`. A plain instruction to look for duplicates goes where they were. The sections listed in `SECTIONS`, built around the lookup, are replaced whole, and a missing heading stops the run.
- The trial start's crew member prints the variable it was given, and the check says no when it is not the copy.
- The counter refuses a client that holds the third run label (`refuse_a_named_label`).

## Don't
- Don't use the block scrub of [[reuse-run-harness-start-tree]] here. A role charter is one paragraph, so it would lose the whole charter.
