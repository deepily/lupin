---
capability: util-host-run-files
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.utils.host_run_files.HostRunFileError@c4f1c1255a, cosa.utils.host_run_files.check_run_id@00a97f8d47, cosa.utils.host_run_files.check_request@3670a4c911,
  cosa.utils.host_run_files.build_start_request@8f18b6bb52, cosa.utils.host_run_files.build_stop_request@07f513d9a9, cosa.utils.host_run_files.write_request@490597856e,
  cosa.utils.host_run_files.read_request@c7a16d491c, cosa.utils.host_run_files.is_expired@45e467cde7, cosa.utils.host_run_files.write_answer@0afcad36b0,
  cosa.utils.host_run_files.read_answer@c2af0e8da3, cosa.utils.host_run_files.read_status@17ed9d5de5, cosa.utils.host_run_files.read_end@0bf1fcd3ab,
  cosa.utils.host_run_files.write_heartbeat@e601d6083c, cosa.utils.host_run_files.read_heartbeat@c1332321c4, cosa.utils.host_run_files.is_watching@56920caf67,
]
---
# Host run files

The files a queue job and the host's run watcher exchange through one shared folder. The job side is [[host-run-follower]].

## The folders
- The job writes only `requests/<run id>.<verb>.request.json`. The verb is `start` or `stop`.
- The watcher answers in `status/<run id>.<verb>.json` and rewrites `status/watcher.heartbeat.json`. The run writes `<run id>.json`, and its cleanup `<run id>.end.json`.
- The module uses only the standard library and `atomic_json`, because the watcher runs a root-owned copy of both.

## Requests
- `check_run_id` allows 1 to 40 of a-z, 0-9 and `-`, with no leading `-`.
- `check_request` returns a request only with exactly its verb's keys, each of the right shape. A pilot start has no cap; any other needs `cap_working_days` above 0, at most 1000.
- `build_start_request` and `build_stop_request` build checked requests. `write_request` writes one in a single rename and replaces an unclaimed one.
- `read_request` trusts nothing. It follows no link, waits on no pipe, reads at most 4096 bytes and checks the file name matches.
- `is_expired` is true for a start more than 300 seconds from now, in either direction. A stop never expires.

## Status
- `write_answer` records the watcher's outcome, `accepted` or `refused`, with the request's own `requested_at`.
- `read_answer`, `read_status`, `read_end` and `read_heartbeat` return `None` for a missing file.
- `write_heartbeat` lists active runs, holds, models and start-reds files. `is_watching` is true for a heartbeat at most 30 seconds old.

## Don't
- Don't read `HostRunFileError` as a missing file. An unreadable or malformed record raises it.
- Don't expect `check_request` to allow a model or a start-reds file. The host decides that.
