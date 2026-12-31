---
capability: mcp-session-spawn-and-reap
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.session_spawner.spawn_sessions@f966052124
  - lupin_mcp.session_spawner.default_fleet_gate@2ee57b8598
  - lupin_mcp.session_spawner.dismiss_sessions@c8218dd9c9
  - lupin_mcp.session_spawner.list_spawned_sessions@47ba7c5ac6
  - lupin_mcp.reap_memento.seats_to_withhold@253ba85cda
  - lupin_mcp.self_respin_core.perform_self_respin@26c890bc9e
---
# MCP session spawn and reap

A manager seat starts, lists and ends Claude Code seats through four MCP tools served by [[cosa-voice-mcp-server]]. The tools resolve identity and config, then call `session_spawner`.

## Spawn
- `spawn_sessions` refuses a count below 1, a count over the spawn cap (code default 8), a fleet-cap breach, or any spawn under skeleton crew. The tool returns `status: "error"`. A one-for-one re-spin that holds a credit is not refused for skeleton crew.
- `default_fleet_gate` answers the skeleton crew switch first. With it on, it refuses every spawn except a re-spin that holds a fresh credit, which goes on to the cap check. Otherwise it allows a spawn when current total plus requested fits the fleet cap. If its census raises, the spawn is allowed.
- On a real spawn each child gets its own seat worktree. A falsy `project` puts the seat in the caller's cwd. Otherwise `project` resolves to a root: the caller's own tree for its own project, a sibling of the main checkout for any other. A missing provisioning script, a refused root or a provisioning failure leaves it in that resolved project root. An occupied slot skips to the next index. With a base tree the seat tree is made from that tree, by the script of the caller's project. Under a run profile with a seat account, the new crew tree is marked trusted for that account. The brief template gets `{role}`, `{manager_session_id}`, `{index}` and `{batch_index}`. `{index}` is the session-name slot, the lowest free number, so it can start above 1. `{batch_index}` is the seat's 1-based position in this call, for picking one brief per seat. A dry run provisions nothing. An unresolvable `project` is refused, dry runs included.
- Each child's environment carries `COSA_VOICE_WORKER_VOICE_MODE`: the INI key `cc session worker default voice mode`, or `inherit` for a role equal to `manager`. A bad key value refuses the whole spawn, naming the key, after the project check. See [[quiet-workers-by-default]]. A child whose launch script exits non-zero is reported `failed`; the rest still launch, and only successes enter the manifest.
- Model is the `model` argument, else the INI per-role key, else the INI default key, else no `--model` flag.
- `seed_memento` is appended to the brief as text; the spawner never reads the file. A seed naming an existing file, after `~` is expanded, sends its absolute path as `COSA_VOICE_SEED_MEMENTO`. A seat with no persona finds its memento that way; a text blob sends a blank value. `seed_expects_memento` is true for an existing file and for one line ending `.md`. So a successor that finds no memento still raises an alarm. A truthy seed on a real spawn also arms a wake watch. `COSA_VOICE_SPAWNED_BY_PERSONA` is blank when the manager has no persona.
- A run profile binds a run's seats and their own spawns ([[run-profile]]). Its path is the `run_profile` argument, else `LUPIN_RUN_PROFILE`, where blank means none. Each child gets the profile's model and a `--settings` deny list with `Agent`, `Task` and `Workflow` added. Its name carries the run id, and its tree is new, cut from the run tree's head. All trees are made before any child starts. The spawn is refused for an unreadable profile, another model or a failed tree. The tool then passes only an explicit `model`. A profile that forbids spawning, found only in the environment, also refuses. `seat_tree` places one seat in an existing directory instead of a new tree. Its row reads `worktree_status` `existing`. The spawn is refused when `count` is not 1, the directory does not exist, or a run profile names another run tree.

## Reap
- `dismiss_sessions` with no names reaps everything in this manager's manifest. Explicit names are not checked against the manifest. Its `seat_trees` entries hold counts and a capped sample of the ignored files, not the full lists.
- With `write_memento` on, the reap DMs seats whose memento is not yet verified and polls for one before killing anything. Seats whose bridge lacks a persona, session or cwd, or that have no bridge, are skipped. They are still killed and named in `memento_alarm`.
- Verified means the byte floor is met and the header parses. The header names that seat's session on its first 8 characters. `written_at` is aware, not in the future and in the window. A memento claiming work unmerged for a commit already in HEAD is `unproven_present`. That verdict comes only after the ask and poll time out. Mtime is ignored.
- `seats_to_withhold` keeps a seat alive on `prior_holder_present`, `unparseable_present` or `timeout_no_memento`. `unproven_present` is killed with a warning.
- A reap that killed a seat whose persona is in `respin_personas` mints one re-spin credit for it. The credit is keyed by the manager's session id, valid for 15 minutes and listed as `respin_credits_minted`. A spawn of exactly one named persona with a seed memento can spend it. Each killed re-spin seat's persona name is also held for 900 seconds, so no other spawn draws it. The held names are listed as `respin_names_held`.
- A raising memento re-check disables the withhold, and the MCP tool has no `force_kill` parameter. The branch probe reports unmerged commits but never withholds a kill; read `memento_alarm` and `withhold_notice` first.
- Only reaped seats' non-terminal store rows are reconciled, except for personas named in `respin_personas`. A row is closed on a positive receipt. Otherwise it goes to its accountable manager, unless that manager is among the seats reaped in this batch, else to the reaping manager. A row that fits none is surfaced as unclassifiable. A row that shares a reaped persona's name but was never touched by that session is skipped and listed under `skipped_other_session`. It is never moved or closed. A seat with no resolvable bridge is not reconciled. If a withheld seat's persona was named in `respin_personas`, its slug lands in `retained_unmatched`.

## List and self re-spin
- `list_spawned_sessions` probes tmux for liveness and reads [[cc-session-bridge]] files for identity. Address a seat by persona only when `persona_state` is `allocated`.
- `self_respin` takes no session id; it resolves the seat from the bridge and refuses a guessed identity.
- It aborts unless the seat's own pressure reading is `over_budget`. It also aborts when a Last Call closes within 60 minutes; if that check cannot be read, it proceeds with a warning.
- It aborts unless the memento is at the seat's slot and carries this cycle's nonce line, fresh within the cycle window.
- A real "no" to its confirmation declines; an offline or timed-out ask counts as yes. It schedules the clear only after the observer marker and fire token read back.
- To replace a seat with a fresh session instead, use `dismiss_sessions` then `spawn_sessions` with `seed_memento`.
