---
capability: repo-tools-symindex-vectors-status
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.symindex.vector_status.read_stale_hours@1424cc7813
  - cosa.repo.symindex.vector_status.age_hours@7805d161b6
  - cosa.repo.symindex.vector_status.compute@35c89d358f
  - cosa.repo.symindex.vector_status.stale_title@f4d979a3ed
  - cosa.repo.symindex.vector_status.stale_row@d08dc3a7e3
  - cosa.repo.symindex.vector_status.check@a91a247441
  - cosa.repo.symindex.vector_status.main@19db45d16d
  - cosa.repo.symindex.vector_refresh.set_counts@90a52dc128
---
# Vector set status

Says whether the stored vector set is stale, files one store row when it is, and drops that row when the set is fresh again. It builds nothing. The refresh job it watches is on [[repo-tools-symindex-vectors-refresh]].

## Running it
- `python -m cosa.repo.symindex.vector_status [--root R]` prints the status as JSON and exits 0 when fresh, 1 when stale. The command line files and closes no row.
- The librarian tick runs the same check whether or not the refresh job is switched on. It runs it after the sync and export, so only on a due or forced tick that passes its guards.
- The summary gets `vector_status` with `stale` and `reasons`. An `OSError` or `ValueError` from the check is logged and leaves it out.

## How it decides
- `read_stale_hours` reads the key `reuse vector stale hours` and falls back to 36 when it is absent, unparsable or not above zero.
- `age_hours( built_at, now )` returns the age rounded to two places, or None when the time has no offset.
- `compute` reads the set's build info, the published index and its searchable entries, the stored purpose lines and the job's state file. It is stale when the set has no build info or its time cannot be read. A set older than the limit is stale only when `vector_refresh.check_fresh` does not call it fresh. It is also stale when the index changed since the build and the daily job has already run today. It names every reason that held.
- That is the refresh job's own rule, and it reads the engines from the server. A switched-off model server leaves them unchecked and is not switched on. A server or file it cannot read, or an info reply of the wrong shape, leaves an old set stale, and the reason says so.
- An index that is not published leaves its fields None. It counts against the set only past the age limit, because the refresh cannot then be asked.
- `set_counts( root )`, in the refresh module, returns `vector_rows` from the live manifest and `index_rows`, the screened ids of the current index. A count it cannot read is None. Every refresh run record carries both.

## Filing and closing the row
- `check( root, now, librarian=None, ... )` also takes optional `stale_hours`, `config`, `environ`, `screen`, `log` and `client`. It computes and writes `vector-status.json` in the refresh job's folder. For a stale set it calls `librarian.hold_or_create`, and the status `row` is `exists`, `created`, `pending` or `unreadable`. A fresh set files nothing.
- `stale_row` returns the fixed title `[LUPIN] reuse vector set is stale` and a body with the reasons, numbers and rebuild command. One open row therefore stands for the condition. Another repo's title takes `other_title_prefix`, and its command ends in `--root <root>`.
- `check` closes when the set is not stale and matches the published index. A set behind the index while the daily job is still due leaves the row open. It calls `close_resolved( title, reason )` on `closer`, or else on `librarian`. `stale_title( other_title_prefix )` names the title.
- The row is **dropped, not done**. A `->done` needs a commit, a test run or an attestation, and a job can mint none of them. A drop needs only a reason, and drops do not count in the closed-vs-new ratio.
- The reason starts `resolved: the set is fresh` and gives `built_at`, the row count and `checked_at`. The status `row` is then `closed`, `held`, `refused` or `unreadable`, and is unset when no row is open. A `not_approved` or `parked` row is `held` for a person.
- With the holding-area default on, a create lands `not_approved`. Titles in `task approval self-closing titles that mint queued` mint `queued` instead (Rick, 11 December 2026). The match is exact, and the creator stamp must end in `(wiki-librarian tick)`. The list holds this row's title for each repo the tick runs on.
