---
capability: reuse-run-harness-seat-wrapper-checks
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  lupin_mcp.reuse_harness.seat_wrapper.check_id@d6a41af8f5, lupin_mcp.reuse_harness.seat_wrapper.check_seat_account@221cfcde5c, lupin_mcp.reuse_harness.seat_wrapper.check_tree@37b230227e,
  lupin_mcp.reuse_harness.seat_wrapper.copy_into@67abfd66ef, lupin_mcp.reuse_harness.seat_wrapper.descendants_of@1ea1d505a0, lupin_mcp.reuse_harness.seat_wrapper.end_descendants@a307a416bb,
  lupin_mcp.reuse_harness.seat_wrapper.hide_from_own_account@d2b148731b, lupin_mcp.reuse_harness.seat_wrapper.home_of_caller@721ac52e0e,
  lupin_mcp.reuse_harness.seat_wrapper.name_of_caller@04f74086bb, lupin_mcp.reuse_harness.seat_wrapper.processes_of@cda5c43d2d, lupin_mcp.reuse_harness.seat_wrapper.reap@92858dacdb,
  lupin_mcp.reuse_harness.seat_wrapper.run_git@d9e09451cd, lupin_mcp.reuse_harness.seat_wrapper.run_step@a20dcb2549, lupin_mcp.reuse_harness.seat_wrapper.stamps_of@53c2a31db8,
  lupin_mcp.reuse_harness.seat_wrapper.tree_of@13483cfb34, lupin_mcp.reuse_harness.seat_wrapper.tail_of@5fc589984b, lupin_mcp.reuse_harness.seat_wrapper.leave_behind@d924038bc5,
  lupin_mcp.reuse_harness.seat_wrapper.check_no_records@09a6fb1715
]
---
# Reuse run harness: the seat wrapper's checks
The helpers behind the verbs of [[reuse-run-harness-seat-wrapper]].
- `hide_from_own_account` runs before any verb. Other programs of the same account then cannot read this one's streams or trace it.
- `check_id` matches the whole id. `check_tree` finds the harness's copy of a commit, and `tree_of` the run's tree in the account's home.
- `check_seat_account` refuses to stop anything unless the account is `lupin-seat`. `home_of_caller` and `name_of_caller` read the password file.
- `check_no_records` refuses when the account can read earlier lookup records, in its runs folder or the shared data folder. An empty folder is no record. It also looks in every earlier run's tree, at `.git/reuse-run`.
- `copy_into` copies a tree and builds an environment that holds nothing of the caller's. `stamps_of` notes the size and time of each file, so a build's changes can be found.
- `run_git` runs git with no hook and no settings but the tree's own. `run_step` runs one build step with no stream of this program, its output to a log file or discarded. `tail_of` reads the end of that log.
- `descendants_of`, `end_descendants` and `reap` stop what a build left running. `processes_of` lists a user's processes.

- The fleet verbs check their arguments with the same whole-match rule. What each seat verb checks on its own side is on [[reuse-run-harness-seat-fleet]].
- `leave_behind` runs in `stop_all` once no process is left. It moves everything in the home that is not on the keep list into `runs/<run id>/left-behind/`, deleting nothing and following no link. The keep list is the two login files, `.venvs`, `.local`, `.cache`, `rights-clone` and `runs`; `.local/share/systemd` is moved as well.
