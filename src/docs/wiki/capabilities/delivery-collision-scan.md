---
capability: delivery-collision-scan
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - scripts.delivery-collision-scan.discover_tips@beba8715c5
  - scripts.delivery-collision-scan.independent_tips@5b4c377218
  - scripts.delivery-collision-scan.commit_file_map@7d4c3076f4
  - scripts.delivery-collision-scan.code_files_of@11d15a5612
  - scripts.delivery-collision-scan.find_rivals@9f73d65f6e
  - scripts.delivery-collision-scan.is_absent_from@6c80157c07
  - scripts.delivery-collision-scan.scan@5e1b1c6959
  - scripts.delivery-collision-scan.main@976d48dd37
---
# Delivery collision scan

Finds files that two or more lines of work edited, where neither edit has reached the target branch. Several engineers once wrote the same fix because a commit in a worktree moves nobody's tree but its author's. It only reads. The repo root comes from the script's own location, never from `LUPIN_ROOT`.

## Finding candidates
- `discover_tips` lists the branches, the HEADs of detached worktrees and the pins under `refs/keep`. A commit is listed once, under all its names, such as `seat-a = keep/boss/a-fix`. A worktree whose folder was deleted counts until git prunes it.
- It splits the tips at the age window, `--max-tip-age-days`, 7 by default. The age is the tip's commit date, so an old commit stays old when it is pinned.
- `independent_tips` drops each tip that the target or another tip contains. What is left is one tip per line of work, so one seat's stacked worktrees are one line.
- `commit_file_map` lists a tip's non-merge commits that are not in the target, with their code files. It also gives each commit's change key, the author date and subject, which an amend or a rebase keeps.
- `code_files_of` returns the code files of one commit, sorted. The scan itself does not call it.

## Comparing lines of work
- Commits with one change key are versions of one change, held by every line that has a version. A change with a version in the target's history is delivered.
- `find_rivals` keeps the changes to a file that some other line does not hold. A commit that two lines share is not a collision, and two different edits on top of it are.
- A change that was squashed, or amended with a new subject, counts as a new change. A seat can then collide with its own old pin.

## Confirming
- `is_absent_from` is true when the first long line a commit added to a path is missing from the target's copy. It is false when the line is present, or when the commit added no long line.
- `scan` reports a change only when every version of it is absent, and only when two lines still hold rival changes.

## Reading a run
- The target defaults to the branch of the main checkout. `--mine` takes a branch, worktree or pin name and fails only on its collisions.
- Every run prints its counts and names the newest lines of work that the age window left out. A collision on those is invisible, not absent.
- Exit 0 means no collision and 1 means a collision. Exit 2 means refused: no tip in the window, no undelivered commit, a git failure such as a missing target, or the deadline passed.
