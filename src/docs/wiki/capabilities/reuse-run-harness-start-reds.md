---
capability: reuse-run-harness-start-reds
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.start_reds.list_path@eedb64481b
  - lupin_mcp.reuse_harness.start_reds.node_id@9ec489ffba
  - lupin_mcp.reuse_harness.start_reds.red_ids@a798aa3375
  - lupin_mcp.reuse_harness.start_reds.run_tier@0ccea240c5
  - lupin_mcp.reuse_harness.start_reds.reported_reds@71e63c8ee8
  - lupin_mcp.reuse_harness.start_reds.settled@f94e2999dd
  - lupin_mcp.reuse_harness.start_reds.restore@5acf42ab18
  - lupin_mcp.reuse_harness.start_reds.causes_of@53c0a107b7
  - lupin_mcp.reuse_harness.start_reds.run_some@bfd2ea3b96
  - lupin_mcp.reuse_harness.start_reds.measure@a9a1157494
  - lupin_mcp.reuse_harness.start_reds.load@eadac007ea
  - lupin_mcp.reuse_harness.start_reds.main@7b3725ade0
---
# Reuse run harness: the unit tests the starting state reddens

A run's starting tree removes the client, the records and, in the arm without the tools, the reuse tools ([[reuse-run-harness-start-tree]]). The unit tests of those parts then fail in every seat's tree. This page covers how that list of tests is measured and handed to a run. The run itself is in [[reuse-run-harness]].

## The command
- `python -m lupin_mcp.reuse_harness.start_reds --repo-root <checkout> --data-root <folder> --frozen-sha <sha>` (`main`). It prints the counts by cause, the count per arm, how many tests were listed and unsettled, and the list's path, then exits 0. A refusal prints `REFUSED` with its code and exits 2.
- The list is written to `start-reds-<sha>.json` in the data root (`list_path`). Its path is then given to a run as `--start-reds` ([[reuse-run-harness-start]]).

## How the list is measured
- `measure` cuts one start tree for each arm of the first pair, `everything` and `nothing`, with `Worktrees.create` ([[reuse-run-harness-worktree]]). It runs the unit tier twice in each. The files of the red tests then run twice in a plain tree from `Worktrees.create_plain`, with the unit network blocked. With no red test, no plain tree is cut. Every tree it cut is removed on every exit.
- `run_tier` runs `src/tests/run-unit-tests.sh` with the tree's own root, source path and venv. `reported_reds` runs a test command with a junit report and returns the ids the report shows failing or erroring. It removes an old report first, so a stale one is never read. A run that ends with a code other than pass or fail, or writes no report, is refused with `TESTS_NOT_RUN`.
- `red_ids` reads the report and `node_id` rebuilds each pytest node id from it. The tree's path is replaced by `<ROOT>`, so one test has one id in every tree. A module that failed to import has no file in the report and is refused with `TESTS_NOT_RUN`, because no node id could leave it out.
- `settled` lists a test when it fails on both runs of some arm and passes on both runs of the plain tree. A test flaky in a start tree is never listed; a test red in an arm on only one run is kept apart as unsettled. The list is the union over the arms, so every arm leaves out the same tests. A full-run-only failure in the plain tree can be listed.
- The file holds the frozen sha, the ids, the unsettled ids and the counts by cause. It also holds, per arm, the count of listed tests red on every run of that arm.

## Counting by cause
- `causes_of` puts the removed parts back into each start tree one at a time, in the order client, records, harness, tools. After each step `run_some` reruns only the files of the tests still red. A test that turns green is counted under the part just put back. A test no part turns green is counted under `other`, and the counts add up to the number listed. `restore` puts back, from the commit, every tracked file under the given paths, and does nothing when none matches.

## Reading the list
- `load` reads a list and returns its ids. A missing or unreadable file, or one measured at another commit, is refused with `NO_START_REDS`. The worktree port writes a run's ids to `src/start-state-deselected.txt` in its tree, and `src/conftest.py` leaves them out of the unit tier.

## Don't
- Don't type the list by hand. It is measured at the frozen sha, and a new frozen sha needs a new list.
