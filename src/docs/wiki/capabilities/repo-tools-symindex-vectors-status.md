---
capability: repo-tools-symindex-vectors-status
pin_algorithm: py3.13.xaad549/ts5.9.3
pins:
  - cosa.repo.symindex.vector_status.read_stale_hours@6e7b2229bf
  - cosa.repo.symindex.vector_status.age_hours@7805d161b6
  - cosa.repo.symindex.vector_status.compute@ff68e32f93
  - cosa.repo.symindex.vector_status.stale_row@0b455e1d02
  - cosa.repo.symindex.vector_status.check@a2c6f4ff66
  - cosa.repo.symindex.vector_status.main@19db45d16d
  - cosa.repo.symindex.vector_refresh.set_counts@90a52dc128
---
# Vector set status

Says whether the stored vector set is stale, and files one store row when it is. It builds nothing. The refresh job it watches is on [[repo-tools-symindex-vectors-refresh]].

## Running it
- `python -m cosa.repo.symindex.vector_status [--root R]` prints the status as JSON and exits 0 when fresh, 1 when stale. The command line files no row.
- The librarian tick runs the same check whether or not the refresh job is switched on. It runs it after the sync and export, so only on a due or forced tick that passes its guards.
- The summary gets `vector_status` with `stale` and `reasons`. An `OSError` or `ValueError` from the check is logged and leaves it out.

## How it decides
- `read_stale_hours` reads the key `reuse vector stale hours` and falls back to 36 when it is absent, unparsable or not above zero.
- `age_hours( built_at, now )` returns the age rounded to two places, or None when the time has no offset.
- `compute` reads the set's build info, the published index and its searchable entries, the stored purpose lines and the job's state file. It is stale when the set has no build info or its time cannot be read. A set older than the limit is stale only when `vector_refresh.check_fresh` does not call it fresh. It is also stale when the index changed since the build and the daily job has already run today. It names every reason that held.
- That is the refresh job's own rule, and it reads the engines from the server. A server or file it cannot read, or an info reply of the wrong shape, leaves an old set stale, and the reason says so.
- An index that is not published leaves its fields None. It counts against the set only past the age limit, because the refresh cannot then be asked.
- `set_counts( root )`, in the refresh module, returns `vector_rows` from the live manifest and `index_rows`, the screened ids of the current index. A count it cannot read is None. Every refresh run record carries both.

## Filing the row
- `check( root, now, librarian=None, ... )` takes optional `stale_hours`, `config`, `environ`, `screen`, `log` and `client` too. It computes, writes `vector-status.json` in the refresh job's folder, and for a stale set calls `librarian.hold_or_create`. The status `row` is `exists`, `created`, `pending` or `unreadable`.
- `stale_row` returns the fixed title `[LUPIN] reuse vector set is stale` and a body with the reasons, the numbers and the rebuild command. One open row therefore stands for the condition.
- For a repo that is not Lupin, `check` passes `other_title_prefix` through. The title then takes that prefix, and the rebuild command ends in `--root <root>`.
- A fresh set files nothing and leaves an open row for a person to close.
