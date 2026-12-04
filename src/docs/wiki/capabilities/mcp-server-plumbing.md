---
capability: mcp-server-plumbing
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.jsonrpc_stdout.reserve_stdout_for_jsonrpc@1aa1d7aa5b
  - lupin_mcp.outbound_api_key.load_outbound_api_key@7d660725f7
  - lupin_mcp.outbound_api_key.outbound_key_failure_detail@dc982aba74
  - lupin_mcp.validation_alert_throttle.is_suppressed@eebe2de026
  - lupin_mcp.validation_alert_throttle.record_sent@15ad247d62
  - lupin_mcp.config_write_lock.lock_dir@8bc366a99d
  - lupin_mcp.config_write_lock.lock_path@a95592c4e2
  - lupin_mcp.config_write_lock.write_lock@bf55f94153
  - lupin_mcp.approved_job_tools.translate_host_path@fcc8189298
  - lupin_mcp.approved_job_tools.request_job_impl@ddc6df2ca7
  - lupin_mcp.approved_job_tools.job_request_status_impl@d1ea5feea0
  - lupin_mcp.cosa_voice_mcp.request_job@ac9faf002f
  - lupin_mcp.cosa_voice_mcp.job_request_status@a56b110072
  - lupin_mcp.podcast_for_rick.podcast_for_rick_impl@f22093503c
---
# MCP server plumbing

Small helpers behind the cosa-voice MCP server ([[cosa-voice-mcp-server]]): the stdout guard, outbound key, alert cooldown, config lock and podcast tool.

## Process and credentials
- `reserve_stdout_for_jsonrpc` gives the JSON-RPC protocol a private copy of stdout and points fd 1 at stderr, so stray prints cannot corrupt a frame. Call it first, once. It also wraps the FastMCP `stdio_server` to write to that channel.
- `load_outbound_api_key` returns the key string from `src/conf/keys/notification-api-claude-code-dev`, or None. It never raises and records why a load failed.
- `outbound_key_failure_detail( endpoint )` renders that cause: file missing, unreadable (mode and owner uid) or empty. Callers put it in the `detail` of a `missing_auth_header` error.

## Alerts, outbox and lock
- `is_suppressed( project )` is true when this project's last delivered validation alert is under six hours old. A missing or corrupt state file, or a clock gone backwards, means send.
- `record_sent( project )` writes the delivery time atomically into `~/.lupin/mcp-validation-alerts.json`. It returns False, and raises nothing, when it cannot write. Record only after delivery.
- The notify outbox, which spools a failed notification and retries it, is described in [[mcp-notify-outbox]].
- `write_lock()` holds an exclusive `flock` for a with block, so two writers of the main configuration file cannot lose an edit. It waits for any holder and releases on error.
- `lock_dir` is `$LUPIN_CONFIG_LOCK_DIR`, else `$LUPIN_FLOW_RATIO_DIR`, else the fleet data root's `flow-ratio` folder. `lock_path` is `.lupin-app.ini.lock` there, outside the source tree.

## Approved-job and podcast tool bodies
- `request_job` POSTs a kind, the translated path and the session's recipient to the ask door once, and returns the card id. `job_request_status` returns the card door's answer as sent. See [[approved-job-door]].
- `translate_host_path( host_path )`, in `approved_job_tools`, turns a seat's absolute path into `<scope>/<relative>`. It refuses a relative path, a missing file, a file in no git repository and a file in a linked worktree.
- `podcast_for_rick_impl` asks for the podcast card, polls it and starts the job on a yes. It takes optional `script_type`, `languages`, `review` and `length` (short, medium or long), sent in the ask body only when given so the card records them. The answer's stance is read by `extract_qualifier_comment`, so a typed comment does not hide a yes. It returns `started`, `dry run`, `declined`, `default_used`, `expired` or an `error` with a reason. See [[rest-core-podcast-cards]].
