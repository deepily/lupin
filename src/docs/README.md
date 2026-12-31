# Lupin Documentation

## API Reference

- **Interactive**: [`/docs`](http://localhost:7999/docs) (Swagger UI) or [`/redoc`](http://localhost:7999/redoc) (ReDoc) — always current, auto-generated from router metadata
- **Quick Reference**: [rest-api-reference.md](rest-api-reference.md) — endpoint summary tables

## Architecture & Concepts

| Document | Topic | Source of Truth |
|----------|-------|-----------------|
| [websocket-architecture.md](websocket-architecture.md) | WebSocket system design, WebSocketManager API | `websocket_manager.py` |
| [vm-test-server.md](vm-test-server.md) | The VM's destructive-test server (lupin-rest-test :8000, local pgvector) | `docker-compose.vm-test-overlay.yml`, `lupin-vm.sh` |
| [websocket-events.md](websocket-events.md) | Event catalog with payload schemas | `lupin-app.ini`, `routers/websocket.py` |
| [websocket-configuration.md](websocket-configuration.md) | WebSocket config keys and tuning | `lupin-app.ini`, `lupin-app-splainer.ini` |
| [websocket-troubleshooting.md](websocket-troubleshooting.md) | WebSocket diagnostic procedures | — |
| [notification-api.md](notification-api.md) | Notification system architecture, lifecycle, proxy | `routers/notifications.py` |
| [agy-maria-notification-bridge.md](agy-maria-notification-bridge.md) | Two-way line between a process outside the fleet and one seat: seat-addressed notify, and a polled JSON-lines inbox | `lupin_cli/agy_inbox/`, `notify_user_async.py` |
| [agy-accept-a-new-version.md](agy-accept-a-new-version.md) | Steps that accept a new agy version after its updater stops the agy runs (`[AGY-UNKNOWN-VERSION]` in a log) | `cosa/orchestration/agy/runtime.py` |
| [wiki/capabilities/approved-job-door.md](wiki/capabilities/approved-job-door.md) | The approved-job door: a session proposes a job of a document, and the recipient's yes starts it as that person. Covers the identity model, the registry, the card payload and the state words | `src/cosa/rest/approved_jobs.py`, `routers/approved_jobs.py` |
| [notification-types.md](notification-types.md) | Catalogue of `type` values + custom state-update types (incl. `commons_broadcast_ack`) | `routers/notifications.py` `valid_types` |
| [lupin-mpa-frontend-architecture.md](lupin-mpa-frontend-architecture.md) | Multi-page app frontend design | Warning: its former code anchor `src/lib/clients/` was deleted; the doc now describes the web frontend only |
| [cost-model-bounded-cc-vs-firewalled-sdk.md](cost-model-bounded-cc-vs-firewalled-sdk.md) | Runbook: move an LLM-driven agent from the direct Anthropic SDK to a bounded Claude Code job (prerequisites, steps, verify, rollback) | `CLAUDE.md` § Cost model |
| [fleet-liveness-and-task-store-architecture.md](fleet-liveness-and-task-store-architecture.md) | **Top-to-bottom** fleet liveness + unified task-store: one store / three readers (Stop-hook self-poke · arbiter :8001 · UI card), the heartbeat seam + `owed_source_from_store` cutover flag + fail-safe, arbiter detectors (staleness/tap-ACK/whole-fleet-stall), manager/worker lifecycle, migration drain | `src/lupin_cli/claude_code/hooks/`, `src/cosa/agents/heartbeat_arbiter/`, `src/cosa/rest/routers/tasks.py` |
| [code-health-onboarding.md](code-health-onboarding.md) | How to put a repository under the code-health tools with one command: prerequisites, arguments, what it does, the two-host split, exit codes. Also copied by hand to the test VM at the same path | `src/lupin_mcp/code_health_onboard.py` |
| [docstring-standard.md](docstring-standard.md) | The eight docstring rules, what the pre-commit doc gate refuses in swept Python, the waiver form, the printed denominator | `src/cosa/repo/doc_lint/gate.py`, `swept_scope.py` |
| [docstring-counted-scope.md](docstring-counted-scope.md) | The count rule for tracked Python files outside the swept scope: the table, the refusal, the one commit that may raise it | `src/cosa/repo/doc_lint/counts.py`, `gate.py` |
| [script-doc-comment-standard.md](script-doc-comment-standard.md) | Rules for doc comments in `.ts`, `.js` and `.mjs` files: what is enforced and what is proposed | `src/cosa/repo/doc_lint/tsdoc_lint.py`, `ts_counts.py`, `ts_docs_only_diff.py` |
| [doc-metrics-dashboard.md](doc-metrics-dashboard.md) | Generated page: docstring tokens and marker rates for each directory of swept Python, before and after the rewrite | `src/cosa/repo/doc_lint/doc_metrics.py` |
| [labelling/set-b-worked-examples.md](labelling/set-b-worked-examples.md) | Draft sheet for Set B reviewers: five disputed Set A pairs worked through the same-job rule table (answers proposed, awaiting Rick) | `src/cosa/repo/labelling/` |

## Agentic Jobs & Recovery

Documentation for automated job recovery (BFE, TFE) and test-suite scheduling.
These three features share a common foundation in `src/cosa/agents/shared/`.

| Document | Topic | Source of Truth |
|----------|-------|-----------------|
| [agents/README.md](agents/README.md) | Subsystem index and "when to read which" decision table | — |
| [agents/bug-fix-expediter-guide.md](agents/bug-fix-expediter-guide.md) | Dead-job auto-recovery agent (BFE) — 6 phases, INI keys, trust-to-git mapping | `src/cosa/agents/bug_fix_expediter/` |
| [agents/test-fix-expediter-guide.md](agents/test-fix-expediter-guide.md) | Test-failure auto-recovery agent (TFE) — clustering (phase zero), `TestSuiteCompletionWatchdog`, 16 INI keys | `src/cosa/agents/test_fix_expediter/` |
| [agents/test-suite-scheduling-guide.md](agents/test-suite-scheduling-guide.md) | `TestSuiteJob` + `/schedule-tests` skill — suite types, monopolize mode, remediation snapshot schema v1.0 | `src/cosa/agents/test_suite/` |
| [agents/shared-fix-primitives-reference.md](agents/shared-fix-primitives-reference.md) | `PlanWriter`, `GitStrategist`, `FixExecutor`, `FIX_PROMPT_BUILDERS` — how to add a new expediter agent | `src/cosa/agents/shared/` |
| [agents/heartbeat-arbiter-routing-guide.md](agents/heartbeat-arbiter-routing-guide.md) | Heartbeat-arbiter routing & recipients — the 13-case→6-tier model, active-manager resolver + phantom guard, two delivery mechanisms, and the health-loop (Loop A → Rick-only) | `src/cosa/agents/heartbeat_arbiter/`, `src/lupin_arbiter_app/` |
| [agents/podcast-generator-google-drive.md](agents/podcast-generator-google-drive.md) | Podcast publishing to the user's Google Drive — one-time OAuth setup, the five INI keys, how to switch it off, failure behaviour | `src/cosa/utils/drive_publisher.py`, `src/cosa/agents/podcast_generator/drive_hook.py` |
| [agents/video-publishing-google-drive.md](agents/video-publishing-google-drive.md) | Publishing narrated videos to a public Google Drive folder — the commands, the two INI keys, takedown, links in documentation | `src/cosa/agents/demo_narration/publish.py` |
| [agents/podcast-generator-length-tiers.md](agents/podcast-generator-length-tiers.md) | Podcast lengths short, medium and long — word bands, turn caps, the one revise pass, the INI keys | `src/cosa/agents/podcast_generator/length.py` |

## Operations & Configuration

| Document | Topic |
|----------|-------|
| [lupin-claude-hooks-settings-reference.md](lupin-claude-hooks-settings-reference.md) | **`~/.claude/settings.json` Lupin runtime knobs** (`heartbeat`, `task_store`, `idle_detection`) read by the hook scripts — schema, defaults, Warning: provisional-location proviso + planned refactor |
| [deployment-runtime-config-examples.md](deployment-runtime-config-examples.md) | Runtime config patterns and examples |
| [vm-new-host-checklist.md](vm-new-host-checklist.md) | Host configuration git does not carry (heartbeat block, manager roster, flow-ratio override, container git trust): symptom, preflight check id and fix for each |
| [database-migrations.md](database-migrations.md) | Database migration procedures |
| [db-login-files-install.md](db-login-files-install.md) | One command that installs the test login's secret files on a new host (`sudo src/scripts/install_db_secrets.py`), its refusals, and what stays manual |
| [post-games/README.md](post-games/README.md) | Post-game retrospectives, tracked, one folder per work-branch version (Rick's ruling) |
| [automated-interactive-testing.md](automated-interactive-testing.md) | Proxy auto-answer testing guide |

## Auth Subsystem

Deep-dive documentation for the JWT authentication system (relocated from `docs/auth/`):

| Document | Topic |
|----------|-------|
| [auth/api-reference.md](auth/api-reference.md) | Detailed auth endpoint specs |
| [auth/architecture-overview.md](auth/architecture-overview.md) | Auth service components, DB schema, sequence diagrams |
| [auth/security-guide.md](auth/security-guide.md) | Production hardening, TLS, key rotation, compliance |
| [auth/operations-guide.md](auth/operations-guide.md) | Deployment, backups, disaster recovery |
| [auth/integration-guide.md](auth/integration-guide.md) | Frontend auth integration patterns |
| [auth/migration-guide.md](auth/migration-guide.md) | Mock-to-JWT migration (historical) |
| [auth/troubleshooting.md](auth/troubleshooting.md) | Auth-specific debugging procedures |

## Verified Against

| Document | Verified Against |
|----------|-----------------|
| websocket-architecture.md | `websocket_manager.py` (24 methods) |
| websocket-events.md | `lupin-app.ini` (18 events) |
| websocket-configuration.md | `lupin-app.ini` (7 keys) |
| websocket-troubleshooting.md | Current auth flow + events |
| rest-api-reference.md | All 19 routers + BFE/TFE/test-suite |
| rest-api-reference.md — retired-door rows only | `routers/_retired_doors.py` `RETIRED_DOORS` (12 doors), guarded by `src/tests/unit/test_rest_api_reference_marks_retired_doors_gone.py` |
| notification-api.md | `routers/notifications.py` (24 routed endpoints, counted from `router.routes`) |
| agents/README.md | BFE/TFE/TestSuite/shared subsystem index |
| agents/bug-fix-expediter-guide.md | `src/cosa/agents/bug_fix_expediter/` (final phase complete, 58 tests) |
| agents/test-fix-expediter-guide.md | `src/cosa/agents/test_fix_expediter/` (197 tests) |
| agents/test-suite-scheduling-guide.md | `src/cosa/agents/test_suite/job.py` + `/schedule-tests` skill |
| agents/shared-fix-primitives-reference.md | `src/cosa/agents/shared/` (3 modules) |
| agents/heartbeat-arbiter-routing-guide.md | `arbiter_routing.py` / `arbiter_job.py` / `manager_resolver.py` / `lupin_arbiter_app/{fleet_arbiter_loop,app,arbiter_live_notify,health_watcher}.py` |
| agents/podcast-generator-google-drive.md | `src/cosa/utils/drive_publisher.py` + `src/cosa/agents/podcast_generator/drive_hook.py` |
| agents/video-publishing-google-drive.md | `src/cosa/agents/demo_narration/publish.py` + `src/cosa/utils/drive_publisher.py` |
| agents/podcast-generator-length-tiers.md | `src/cosa/agents/podcast_generator/{length,script_types,orchestrator}.py` |
