---
capability: bounce-control-scripts
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - scripts.bounce_dev_warn.main@a30da432f1
  - scripts.capture-bounce-resubmit.parse_test_types@ba7a844a6a
  - scripts.capture-bounce-resubmit.build_capture_record@d0a0d4e400
  - scripts.capture-bounce-resubmit.QueueClient@db8b79546a
  - scripts.capture-bounce-resubmit.capture@c4cc90ee5e
  - scripts.capture-bounce-resubmit.save_capture@57202677da
  - scripts.capture-bounce-resubmit.resubmit@42d535be6a
  - scripts.capture-bounce-resubmit.run_capture_bounce_resubmit@235605c29d
  - scripts.capture-bounce-resubmit.format_report@ec464d881b
  - scripts.capture-bounce-resubmit.main@48e89fdc14
  - scripts.compose_drift_probe.compose_tmpfs@328800b350
  - scripts.compose_drift_probe.compose_mounts@ecc751a14c
  - scripts.compose_drift_probe.inspect_mounts@65370334c8
  - scripts.compose_drift_probe.inspect_env@6049eb4b38
  - scripts.compose_drift_probe.drifted_fields@714d898028
  - scripts.compose_drift_probe.shell_pass_through_keys@467b600c70
  - scripts.compose_drift_probe.run_json@5c68f8c59a
  - scripts.compose_drift_probe.compose_argv@34bbe024a2
  - scripts.compose_drift_probe.probe@d33d266caa
  - scripts.compose_drift_probe.main@9c17bfd4f9
---
# Server bounce control scripts
Scripts that guard a container bounce ([[dev-server-lifecycle]]). A bounce of the `:8000` test container destroys its in-memory queue.
- `capture-bounce-resubmit.py` captures the pending queue, bounces, and resubmits every job, including other owners' jobs. It is a dry run unless `--apply` is given.
- `parse_test_types` recovers the suite names from a queued job's display string. `build_capture_record` turns one queue entry into a capture record.
- `QueueClient` is its HTTP client. `capture`, `save_capture` and `resubmit` list, persist and resend the jobs.
- `run_capture_bounce_resubmit` runs the whole control, `format_report` renders it, and `main` returns 0 for ok, 2 for missing credentials and 1 when the bounce fails.
- `bounce_dev_warn.py` posts the pre-bounce warning and waits for each recipient to ack. `BOUNCE_MINUTES_AHEAD` makes the message say the restart comes in that many minutes, not now. Its `main` is the entry point.
- `compose_drift_probe.py` compares a running container with the compose service that built it. A restart keeps old tmpfs, mounts and environment values.
- `compose_tmpfs`, `compose_mounts`, `inspect_mounts` and `inspect_env` put both sides in one shape. `compose_mounts` also counts each file-backed compose secret as a read-only bind mount at `/run/secrets/<target>`, because compose lists secrets apart from volumes. A tmpfs mount has an empty source on both sides, so it never reads as drift on that alone.
- `drifted_fields` names every compose value the container lacks. A blank environment key is skipped only when it is a shell pass-through key and the container holds a value. Then the blank came from a shell variable the caller did not export. A key compose sets to a literal empty value is compared like any other.
- `shell_pass_through_keys` finds those keys. It renders the service a second time with a unique marker exported for each blank key. A key that renders as the marker is a pass-through. A failed second render makes `probe` answer unknown.
- `run_json` and `compose_argv` run the docker commands. `compose_argv` names the project, its directory, each env file the container was created with and each config file, all read from the container's own labels. A failed command raises with the step and exit code, tagged "(permission denied)" when that is the cause. The error never carries compose's output, which can quote a secret from an env file. `probe` makes the comparison (it passes the rendered secrets' host files to `drifted_fields`), and `main` prints the verdict. For tmpfs or mount drift, exit 10, it adds one `RECREATE_ARG=` line per argument of the recreate command. For environment drift, exit 11, it prints that command for a person instead.
