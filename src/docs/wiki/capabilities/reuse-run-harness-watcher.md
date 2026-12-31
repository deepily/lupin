---
capability: reuse-run-harness-watcher
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  lupin_mcp.reuse_harness.host_watcher.Watcher@e65ebd0d80, lupin_mcp.reuse_harness.host_watcher.free_gb@afaf309987, lupin_mcp.reuse_harness.host_watcher.load_config@60100c0e4e,
  lupin_mcp.reuse_harness.host_watcher.log@bbb1d0a4ee, lupin_mcp.reuse_harness.host_watcher.main@17cf2e6e62, lupin_mcp.reuse_harness.host_watcher.now_utc@4ee93caf1c,
  lupin_mcp.reuse_harness.host_watcher.serve@761825d8ab, lupin_mcp.reuse_harness.unit_start.StartRefused@4b2a390b42, lupin_mcp.reuse_harness.unit_start.active_units@f41d6f07e8,
  lupin_mcp.reuse_harness.unit_start.clean_up@73c535d38f, lupin_mcp.reuse_harness.unit_start.cleanup_words@c9d850bd00, lupin_mcp.reuse_harness.unit_start.held_runs@28f7578c1e,
  lupin_mcp.reuse_harness.unit_start.main@8daf3dfb97, lupin_mcp.reuse_harness.unit_start.start@7c5d4881d5, lupin_mcp.reuse_harness.unit_start.start_lock@718e4dfdf9,
  lupin_mcp.reuse_harness.unit_start.status_dir_of@fb8acd7a3d, lupin_mcp.reuse_harness.unit_start.unit_words@f8320ac17c, lupin_mcp.reuse_harness.unit_start.user_environ@52f6659059,
]
---
# Reuse run harness: the host watcher

The VM host's service that starts and stops runs for the queue job ([[host-run-follower]]). The two share the files of [[util-host-run-files]]. It runs from a root-owned copy.

## Watcher
- `main` takes `--config`; `load_config` refuses a settings file with a missing or unknown key.
- `serve` polls every 2 seconds and logs each distinct error once with `log`.
- `Watcher.poll` serves stop requests before start requests, then writes the heartbeat. A watcher that cannot ask systemd writes none.
- Each request file is removed before it is acted on. A bad one is answered `refused`.
- A start is refused when stale, cancelled, a reused id, a disallowed model, no such start-reds list, or short disk (`free_gb`). `now_utc` is its clock.
- A stop asks an active run to stop, or starts a cleanup for a run that left a hold file. Its reason is `stopping`, `cleaning` or `nothing_left`.

## Unit starter (`unit_start`)
- `main` serves `harness-run` and `harness-cleanup`, with exit 3 for a refused start. The watcher imports the same module.
- `start` refuses with `StartRefused` when a hold file exists or a run unit is active. `start_lock` lets one starter at a time look.
- `held_runs` lists hold files and `active_units` the run ids with a live unit. A failed systemd query raises and never means none.
- The unit gets the experiment's variables through `unit_words`, and SIGINT on stop. `cleanup_words` runs after it however it ends.
- `clean_up` starts the cleanup as its own unit, and waits for it when asked.
- `status_dir_of` picks the shared status folder if writable, else the experiment's. `user_environ` adds what `systemctl --user` needs.

## Don't
- Don't add roots or safety flags in the job. The host adds them.
