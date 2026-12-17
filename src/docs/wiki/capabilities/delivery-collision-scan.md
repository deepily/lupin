---
capability: delivery-collision-scan
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - scripts.delivery-collision-scan.discover_tips@72ae7d1b80
  - scripts.delivery-collision-scan.independent_tips@5b4c377218
  - scripts.delivery-collision-scan.commit_file_map@98a309ef3a
  - scripts.delivery-collision-scan.code_files_of@ad033c72b9
  - scripts.delivery-collision-scan.find_rivals@9f73d65f6e
  - scripts.delivery-collision-scan.is_absent_from@952bbcccc0
  - scripts.delivery-collision-scan.scan@6d528cd725
  - scripts.delivery-collision-scan.main@26141e85bb
---
# Delivery collision scan

Finds files that two or more lines of work edited, where neither edit has reached the target branch. Several engineers once wrote the same fix because a commit in a worktree moves nobody's tree but its author's. It only reads. The repo root comes from the script's own location, never from `LUPIN_ROOT`.

## Finding candidates
- `discover_tips` lists the branches, the HEADs of detached worktrees and the pins under `refs/keep`. A commit is listed once, under all its names, such as `seat-a = keep/boss/a-fix`. A worktree whose folder was deleted counts until git prunes it.
- It splits the tips at the age window, `--max-tip-age-days`, 7 by default. The age is the tip's commit date, so an old commit stays old when it is pinned.
- `independent_tips` drops each tip that the target or another tip contains. What is left is one tip per line of work, so one seat's stacked worktrees are one line.
- `commit_file_map` lists a tip's non-merge commits that are not in the target, with their code files. It also gives each commit's change key, the author date and subject, which an amend or a rebase keeps.
- `code_files_of` returns the code files of one commit, sorted. The scan itself does not call it.

## Comparing and confirming
- Commits with one change key are versions of one change, held by every line that has a version. A change with a version in the target's history is delivered.
- `find_rivals` keeps the changes to a file that some other line does not hold. A commit that two lines share is not a collision, and two different edits on top of it are.
- `is_absent_from` is true when the first long line a commit added to a path is missing from the target's copy. It is false when the line is present, or when the commit added no long line that decodes as UTF-8.
- `scan` reports a change only when every version of it is absent, and only when two lines still hold rival changes.

## Reading a run
- The target defaults to the branch of the main checkout. `--mine` takes the name of a branch, detached worktree or pin. It fails only on collisions of the lines that contain a tip of that name, so work stacked on it counts. Two lines with one name are shown with the sha of their tip.
- Every run prints its counts and names the newest lines of work that the age window left out. It also names each worktree whose HEAD git cannot read. A collision on those is invisible, not absent.
- Exit 0 means no collision and 1 means a collision. Exit 2 means refused, and is never a clean run. The causes are no tip in the window, no undelivered commit or a passed deadline. A `--mine` name that is unknown, or has a tip outside the window, is also refused. Any git failure is also exit 2, such as a missing target, an unreadable file or no worktree list.

## Limits: what it misses or over-reports
- One commit amended differently by two seats, or amended after its delivery, counts as one change and is not reported.
- A file renamed or deleted in one line and edited in another is not reported.
- Uncommitted edits and file names that are not UTF-8 are not seen. Git leaves out a worktree whose `gitdir` file is missing, so the run cannot name it.
- A change that was squashed, or amended with a new subject, counts as new, so a seat can collide with its own old pin.
