---
authorized_by: task:d8d88860-4d1e-4a79-96a1-0fd67d87fba2
doc_kind: review
---

# Cascade revision handoff: code-health abstraction

Chloé 🗼 (author), 11 Nov 2026. Written for the lupin-resident session that builds §6.3 step 1 and for the `lupin-mobile` session that owns step 2. It is readable without the cascade topic files, DM threads or the Step 8 summary. Measured from lupin at `870c42685`, the revised plan merged by María, and from the commons topic `cascade-code-health-abstraction`.

## 1. Purpose and cross-reference

The input plan is `2026.11.09-abstracted-source-code-duplication-and-reuse-services.md` in this folder (the census of the five code-health services and the proposal to abstract them for other repos). Rick ordered a cascaded review of it (row `898c93d8`). The cascade ran on 11 Nov 2026 and closed all four sections, A to D. Rick then ruled the three open items, and the plan was revised and re-reviewed.

This document is the hand-off, not the plan. It says what the cascade changed, what Rick ruled, what stays open, and who builds what. The plan is the specification; where this document and the plan disagree, the plan wins and this document is the bug.

The task-stub manifest that accompanies it is `src/docs/plan-stubs/2026.11.09-abstracted-source-code-duplication-and-reuse-services.stubs.json` (26 steps in 5 phases, 31 rows with the phase rows). The phase headings it validates against are at the end of this document, because the plan itself carries no `## Phase N` headings.

## 2. Cascade telemetry

Cast: author Chloé, Stage 1 Rachel (usability and reuse), Stage 2 John (viability and gap), Stage 3 Pocholo (ownership), manager María. The cast was spawned at 13:21 EST on 11 Nov; Sections A and B closed at Stage 3 at about 13:35 and C and D at about 13:37 (commons timestamps).

| Section | Content | Stage 1 | Stage 2 | Stage 3 | Total | Inconsistency | Cosmetic |
|---|---|---|---|---|---|---|---|
| A | §4 couplings, §5 per repo versus shared | 6 | 4 | 3 | 13 | 10 | 3 |
| B | §6.1 per-repo settings, Q1 | 8 | 6 | 5 | 19 | 14 | 5 |
| C | §6.2 seams, Q2 | 9 | 6 | 6 | 21 | 21 | 0 |
| D | §6.3 packaging, §7 owed work, Q3, §8 | 7 | 5 | 6 | 18 | 11 | 7 |
| **All** | | 30 | 21 | 20 | **71** | **56** | **15** |

- **Foundational findings: none.** Nothing was escalated during the run.
- **Closure:** every finding was classified `revised` except A's V2 and V4 (`documented`, moved to §7 items 8 and 9), D's D4 (`documented`, then settled by John's read of the code), and D-O6 (`kept`, an item for Rick).
- **One finding was raised in severity** (C9, cosmetic to inconsistency) and **one backflow into a closed section** occurred (A's group 8, cosmetic, found by the author).
- **Rick's rulings** arrived after Stage 3 and needed a revision outside the cascade: commit `2af7b2bba`, then the light-review fixes `870c42685` (§4).
- **Not measured:** verbatim-accept rates, and message counts per section against the budget of 25.

Commit trail (author tip, with the merge where María reported one):

| Step | Commit |
|---|---|
| Cast manifest | `816f4a5b0`, `dfc477f65` (merged `30455b16d`) |
| A, B, C, D Stage 1 fixes | `8c2c09d64`, `235170c07`, `c6e41a276`, `1da17b578`, `377bb93cf` |
| A and B Stage 2 and 3 | `e29d4facd`, `b3089b2bc`, `c58a49baa`, `07acc1c73` (merged `cc9ee3f93`) |
| C and D Stage 2 and 3 | `ba68924cc`, `622465533` (merged `049ccac2d`) |
| Step 8 summary | `8443edd67` (merged `ac0cf9e0a`) |
| Rick's rulings folded in, then the review fixes | `2af7b2bba`, `870c42685` (merged by María) |

## 3. Per-section revision summary

The input plan had no acceptance criteria. Every AC below was created by the cascade, with an `EXECUTOR` tag and the 100% lines, branches and functions assertion (Lupin's coverage rule, `src/tests/run-coverage-gate.sh`). None is verifiable until its code exists.

### 3.1 Section A: couplings, per repo versus shared (13 findings)

- **Findings closed:** 10 inconsistency, 3 cosmetic. The main ones: the nine groups now cite full paths and the real constants (`LUPIN_PY_PACKAGES`, `LUPIN_JS_DIRS`, `TESTS_DIRS`, the `tests_spec` branch); group 6 names both compose mounts and the single-root loader; group 7 is split into "already a parameter" and "still a constant"; §5 states that merge gates are not a per-repo copy, the co-residence assumption with `:7999`, and that the onboarding baseline cost is unmeasured.
- **Documented, not revised:** the nine groups are **sampled, not a census** (§7 item 9), and the `lupin-mobile` baseline cost is **not measured** (§7 item 8).
- **Impact on ACs:** none created in A. §7 items 8 and 9 carry executors and done-signals.

### 3.2 Section B: per-repo settings (19 findings)

- **Findings closed:** 14 inconsistency, 5 cosmetic. The settings are now **eight per-repo INI keys and one global key** in `lupin-app.ini` (§6.1), each with a default equal to today's value, a reader, and a splainer twin. The `.code-health.yml` was dropped after Rick's ruling (§4).
- **Moved out of the settings:** schedules stay in `src/conf/job-registry.json`; judge model and Jev version are code pins; `notify.on`, `doc_lint.standard`, `doc_lint.gates` and `remediation.filing` were dropped because nothing reads them.
- **ACs created:** B-AC1 to B-AC7 (census of keys and twins, defaults, bad values, path refusals, the real INI read through the real reader, key census with a name check, and the ledger sync with its drift check).

### 3.3 Section C: the seams (21 findings)

- **Findings closed:** 21 inconsistency. The direction: **a seam is a name and a contract for an existing thing, never a new class.** Eight seams: `IndexSpec` (widened), `DataRoot` (`fleet_data_root`), `EmbeddingProvider`, `Judge` (duplicate check only; the doc-lint judge is a separate seam), `TaskStoreAdapter`, `Notifier` (`hook_link_tick`), `Scheduler` (`job-registry.json` plus `cron_generate.py`, which gains a repo key), `Gate` (the fixed hook chain).
- **Pinned:** the doc-lint rule list (`rule_lists.py`, ruling `b42eb0de`) is a pin; its drift since the freeze is cited with its rows.
- **ACs created:** C-AC1 to C-AC10, including the one-time mutation arm (C-AC3), the embeddings-route census (C-AC4, red until §7 item 10 lands), and the ceiling move (C-AC10).

### 3.4 Section D: packaging, owed work, Q3, §8 (18 findings)

- **Findings closed:** 11 inconsistency, 7 cosmetic. §6.3 is the one packaging list. The installer composes `install-git-hooks.sh` and `cron_generate --install` and checks `install-cosa-voice.sh --check-only` as a precondition. Q3 states the real mount mechanism (a bind mount cannot take a glob) and the corrected costs of the alternatives. The two-week gate has a start event and a literal pass signal.
- **ACs created:** D-AC1 to D-AC4, plus D-AC3b (the container reads the new repo's vectors after the recreate).

### 3.5 Cross-section dependencies and shared state

```mermaid
flowchart LR
    A["A: couplings"] --> B["B: INI keys"]
    B --> C["C: seams read the keys"]
    C --> D["D: packaging order"]
    B --> D
```

- The keys in B are what C's seams read; C's `Scheduler` change (a registry repo key) and `duplicate_check_daily.py` ceiling change both depend on B's keys existing first.
- D's installer writes B's keys and runs C's ledger sync; D's phase order follows from "name existing seams" in C, not from a new package.
**Shared state the builder must treat as interaction pairs:**

| State | Writers | Readers or other writers |
|---|---|---|
| The Jev ledger file (`jev-spend-ledger.jsonl`, one per repo folder) | the §6.1 sync (`create`, `set_limit`); every Jev run (`begin_run`, spend, end) | the drift check at the start of each Jev run; the shadow audit's lifetime check (`reuse_shadow.py`) |
| `lupin-app.ini` per-repo keys against the ledger's limit row | the INI (the single source) and the sync | the drift check, which fails loud when they differ |
| The duplicate check's run history (`runs.jsonl`, `job-summary.json`, `run.lock`, `daily.log`) | the duplicate check (path moves from `io/` to `code-health`, step `ph1-s12`) | the registry entry's `summary_path`, `lock_path`, evidence path and `cron_log`; the jobs page; the status page |

- Build order: B's keys, then the sync and the ceiling move, then the seams, then `lupin-mobile`, then the package, then the plugin (§6.3).

## 4. Cross-section ratification summary

**Rick's three rulings, 11 Nov 2026 (card answers):**

| # | Ruling | Effect on the plan |
|---|---|---|
| 1 | **Q3: one read-only mount line per repo** (the plan's stance) | Q3 marked ruled; each onboarding needs a compose edit and `--force-recreate` of `:7999` and `:8000` |
| 2 | **All code-health settings live in Lupin's INI.** In his words: "if these are services that are created or abstracted by Lupin and provided to other repos then yes that information should live in Lupin's configuration file." | `.code-health.yml` retired; keys on the `external repo <name> ...` pattern; the duplicate check's per-run ceiling (800) moves from the registry argument to an INI key; schedules may stay in the registry, and any limit or budget lives in the INI |
| 3 | **Per-repo Jev limit as an INI key is the single source; the lifetime cap is kept** | `external repo <name> jev token limit` (Lupin's default 1428571428, the ledger's limit row read 11 Nov); one new thin sync writes the ledger from it, with a drift check; `reuse shadow audit lifetime token limit` stays as Rick's separate backstop |

**Step 9 light-review fixes S9-1 to S9-6 (`870c42685`, approved by Pocholo):**

- **S9-1:** two guards in `duplicate_check_daily.py` (`:1005`, `:1006`) refused a run without `--ceiling`; they now accept the INI key, a blank key still refuses naming the key, and C-AC10 covers it.
- **S9-2:** a registry row, not a listing in `external repos`, turns code health on for a repo; B-AC6 checks the directory-name match only for repos with a row. `par-pacific` and `claude-plans` do not match their directory names and stay off.
- **S9-3 to S9-6:** coverage wording on B-AC2, B-AC3 and B-AC5; Open sub-question 4; the drift check runs at the start of every Jev run and at the end of onboarding; leftover wording.

**Manager ruling on Q2's consequence (María, 11 Nov; not one of Rick's rulings):** Q2's move stays: the duplicate check's run history moves from `io/` to the `code-health` leaf under `fleet_data_root`, **every** `io/` reference in the code-health jobs follows (the five registry paths, six code lines in four files, measured at `12082dcde`), and the jobs page, the status page and the history command must read the moved files. This was an unwritten consequence in the plan until the Step 9 light review (H1, then R1 and R2). It is manifest step `ph1-s12`; C-AC1, C-AC2 and D-AC1 say "unchanged except the run-history location", and C-AC5 says "the same 17 lines except the cron-log path".

**Retired during the cascade:** a second settings file; `TaskSink` and `RepoSpec` as new classes; `Embedder` as a new wrapper; `judges.*`, `schedule.*`, `notify`, `doc_lint` and `repo.branch` as settings.

**Recon checklist, resolved** (every item from the plan's preface):

| Item | State |
|---|---|
| 100% lines, branches and functions | CARRIED: on every AC and every seam's code |
| Coverage does not reach `lupin-mobile` | CARRIED: step 2's lupin-side code is covered, the repo's own code follows its repo's rules |
| `lupin_mcp` is ratcheted, not swept | CARRIED: new code there is held to the ratchet table |
| Nested repos are separate | CARRIED: a `lupin-mobile` session builds step 2 |
| Path management | RESOLVED: every key path is relative to the repo root; the data subdir is a leaf under `fleet_data_root` |
| `REUSE-OUTCOME` per new definition | CARRIED: C-AC6 and the reuse gate; the one new thing is the ledger sync, with its lookup recorded in §6.1 |
| No test or job touches a GPU | CARRIED: C-AC4 states it |
| Seats install nothing in cron | CARRIED: D-AC3 and the Phase 1 gate step are `EXECUTOR: HUMAN` |
| Build belongs to a lupin-resident session | CARRIED (row `898c93d8`) |
| `:8000` serves the main checkout, check idle first | CARRIED at build time: D-AC1 names the scheduled path and `venue_idle` |

## 5. Post-cascade fold bundle: open items

None of these is a decision for Rick. Each has an owner and a done-signal in the plan.

| Item | Where | Owner and done-signal |
|---|---|---|
| **Open sub-question 1**: what carries a third repo's merge gate | §6.3 step 3 | The step 3 builder; done when the choice is written and a test shows a failing merge-gate input refused |
| **Open sub-question 2**: whether `lupin-mobile` retires its vendored doc-lint copy | §6.3 step 3 | Same builder; decided at step 3 |
| **Open sub-question 3**: `module_base` has no INI key | §6.2 | The step 1 builder; one outcome written and tested |
| **Open sub-question 4**: whether the shadow audit's per-drain ceiling becomes per repo | §6.1 | The step 1 builder; outcome written, census count updated if a key is added |
| §7 item 8: `lupin-mobile` baseline cost | §5, §7 | A `lupin-mobile` session |
| §7 item 9: dated census of couplings | §4, §7 | Any lupin seat; a timestamped table replaces the nine-group sample |
| §7 item 10: route `vector_build.py:61` through `EmbeddingProvider` | §6.2, C-AC4 | The step 1 builder; lands before or with C-AC4 |
| **Pocholo's leftover 1:** what `reinstall_command` prints for the ceiling | `duplicate_check_daily.py:523-528` (`limit_flag`, `reinstall_command` print `--ceiling N`) | **Manifest step `ph1-s13`.** After the ceiling moves to the INI, the printed install text must either omit `--ceiling` or print the INI key; the step 1 builder chooses and tests both cases |
| **Pocholo's leftover 2:** a negative control for B-AC6 | §6.1 | **Manifest step `ph1-s14`.** A registry row whose repo name differs from its directory must make the check fail |
| The run-history move from `io/` to the `code-health` leaf (Q2) | §6.2 `DataRoot`, C-AC2, C-AC5 | **Manifest step `ph1-s12`** (manager ruling, §4): every `io/` reference of the code-health jobs follows, starting from the five registry paths (`src/conf/job-registry.json` lines 34, 39, 55, 60, 83) and the code lines named in the step; the jobs page, the status page and the history command read the same records |
| The `lupin-mobile` owner and manager row | §6.3 step 2 | **Filed:** row `e1778814-f4fa-4def-a222-402d64379f07`, owned by Tiffany. Phase 2 step 1 in the manifest checks it is live |
| ~~Whether the 1 Oct change to `rule_lists.py` (`34988c0f7`) carried Rick's word~~ | §6.2 | **Closed:** Rick ruled keep (row `6b65f04e`). The plan's §6.2 paragraph now says so too |

## 6. Workflow-guidance index (candidates; each cites its anchor)

The deeper redline in planning-is-prompting is not written; the Manager files it.

1. **A late direction needs a sweep across sibling sections.** The "registry wins, the file holds no schedule" direction (B Stage 2) contradicted text already in Section A (group 8); found only because a grep for the old key name was run. Anchor: backflow classification on commons, 11 Nov 13:34 EST.
2. **A "move X to Y" ruling needs the reader code read, not only the plan.** Moving the ceiling to the INI hit two argument guards that refuse a run without `--ceiling` (S9-1). Anchor: light review at `2af7b2bba`.
3. **A census AC must be run against the live population before it is written.** B-AC6 was red the day it was written because two registered names differ from their directories (S9-2). Anchor: same review.
4. **A receipt must be a commit on a branch.** The store refused a receipt for a commit that existed only under `refs/archive/`. A seat whose branch is guarded cannot close its row until the manager merges. Anchor: transition refusal on row `b73470ed`, 11 Nov.
5. **`src/rnd/` accepts only `.md`**, so a stub manifest cannot live next to its plan; it lives in `src/docs/plan-stubs/`. The importer's `validate` also needs `## Phase N` headings in the file `plan_ref` names, which a review-cascade plan does not have. Anchor: `plan-stub-manifest.md` §3 and this hand-off.
6. **Reviewer citations drift.** Four of the Stage 1 findings carried a wrong path or line; each cite was re-opened before use. Anchor: author deposit on the `post-game` topic, 11 Nov.
7. **"Add EXECUTOR tags to every AC" is an instruction to create ACs when a section has none.** The review cascade input here had no ACs at all. Anchor: author deposit, same.
8. **A decision made after Stage 3 sits outside the cascade's 1-revision cap.** Rick's rulings needed their own revision and re-review; the workflow does not say how that loop is counted. Anchor: rows `b73470ed` and `d8d88860`.
9. **The light-review cap was exceeded once on this run, because the reviewer's own count was short.** A move ruling needs a census of every reader before the step is written: the run-history move was first scoped to four registry lines (H1) and then widened to every `io/` reference in the code-health jobs (R1, R2). Anchor: light-review re-check of `12082dcde`, 11 Nov.

## 7. Hand-off statement

**Who builds what.** A **lupin-resident session** builds §6.3 step 1 (Phases 0 and 1 in the manifest): row `898c93d8` is Rick's order that the build is lupin-resident. A **`lupin-mobile` session** owns step 2 (Phase 2); that row is filed as `e1778814-f4fa-4def-a222-402d64379f07`, owned by Tiffany. Steps 3 and 4 (Phases 3 and 4) are built after two repos run cleanly, by a lupin-resident session. **Owners in the manifest:** `owner_persona` is `cheech` for Phases 0, 1, 3 and 4. Phase 2 belongs to `tiffany`, but the importer takes one owner per manifest (`plan_stub_import.py` writes `m["owner_persona"]` on every row, and its phase fields have no owner), so Phase 2's steps carry `owner_role: tiffany (lupin-mobile session)` and the manager reassigns those rows after the import. **The correlation key `epic:code-health-abstraction-build` is kept** (María, 11 Nov).

**Order and gates.** Hold any third repo until one week (7 green days) of green scheduled runs on Lupin and `lupin-mobile` (14 → 7 on 4 Dec 2026: Rick's ruling by card at about 20:45 EST, relayed by María, "Cut all four (Recommended)"; list in planning-is-prompting `src/rnd/2026.12.04-fourteen-day-green-gates-census.md`.) (Rick's decision 1; the window is defined in §6.3 step 2). Nothing in the plan is built yet; nothing in Lupin changes behaviour until step 1's ACs pass.

**Standing rules the builder must follow:**

- 100% lines, branches and functions on every file changed; a coverage run is never scoped when its output is read as a list.
- Commit with `git commit -F <file> -- <paths>`; never attach a heredoc to the commit line. Stage only your own files; never `git add .`.
- Seats never install cron lines. Rick runs `cron_generate --install`.
- Venues: unit and inline smoke on `:7999`; the merge pyramid's `:8000` rows go through `POST /api/v2/submit` after `python -m cosa.rest.venue_idle --port 8000` answers idle (exit 0). No test or job touches a GPU.
- Work in a worktree under `.claude/worktrees/`, with `LUPIN_ROOT` and `PYTHONPATH` both pinned to it.
- Every new definition carries a `REUSE-OUTCOME` line; the reuse gate checks it.
- Each new INI key gets a splainer twin in `lupin-app-splainer.ini`.
- `src/conf/lupin-app.ini` is always committed when modified, in its own commit when a merge is blocked on it.

**What the builder can rely on:** every claim in §6.1 and §6.2 cites a file and line at `870c42685`; the figures labelled "not measured" are not guesses. **What the builder must not assume:** that the sync command's name is final (`python -m lupin_mcp.reuse_ledger_sync` is proposed), that any AC is executable before its code exists, or that registering a repo in `external repos` turns code health on.

## Phase 0: Owed work first

The three owed items of §7 (4, 8, 9). Steps `ph0-s1` to `ph0-s3` in the manifest. Run first so the census and the baseline cost are known before the keys are written.

## Phase 1: INI keys and seams in cosa

Section 6.3 step 1. Steps `ph1-s1` to `ph1-s14`: the keys, the ledger sync, the ceiling move, `IndexSpec`, the `Scheduler` repo key, Rick's cron install (a gate), the embeddings route, the contract paragraphs, the run-history move, the `reinstall_command` text, the B-AC6 negative control and the merge pyramid (`ph1-s11`, last). Open sub-questions 3 and 4 are decision steps here.

## Phase 2: lupin-mobile as repo 2

Section 6.3 step 2. Steps `ph2-s1` to `ph2-s3`: a check that the owner row is live, the registry rows and keys, and the one-week green gate (7 green days, ruled 4 Dec 2026).

## Phase 3: Installable package and installer

Section 6.3 step 3. Steps `ph3-s1` to `ph3-s4`: Open sub-questions 1 and 2 as decisions, the installer, and the mount check after the recreate.

## Phase 4: Claude Code plugin

Section 6.3 step 4. Steps `ph4-s1` and `ph4-s2`: move the wrappers, then the new plugin manifest.

## Reuse review: coupling census script (row 43f4a504, step ph0-s3)

The census script was first written with its own `tracked_files` and `head_sha`. The lookups showed `cosa.repo.doc_lint.cli.tracked_files( root, ( "", ), scoped=False )` lists every tracked file from git, and `cosa.repo.doc_lint.range_gate.git` runs a git command and raises on failure. The script now calls both, so those two definitions are gone. Each remaining definition's search candidates are listed below with a ruling.

SEARCHED cosa.repo.coupling_census.validate_needles :: rs-9ff2becfc4 :: lupin_mcp.session_spawner.spawn_sessions :: UNRELATED :: starts sessions; shares only the words requires and ensures
SEARCHED cosa.repo.coupling_census.validate_needles :: rs-9ff2becfc4 :: cosa.rest.routers.tasks.create_task :: UNRELATED :: a task-store endpoint, validates a task payload
SEARCHED cosa.repo.coupling_census.validate_needles :: rs-9ff2becfc4 :: cosa.rest.task_store_rules.validate_transition :: UNRELATED :: validates a task status change, not a needle table
SEARCHED cosa.repo.coupling_census.validate_needles :: rs-9ff2becfc4 :: cosa.rest.routers.notifications.notify_user :: UNRELATED :: a notification endpoint
SEARCHED cosa.repo.coupling_census.validate_needles :: rs-9ff2becfc4 :: cosa.rest.routers.tasks._apply_transition_under_lock :: UNRELATED :: a task transition under lock
RULING cosa.repo.coupling_census.validate_needles :: DISTINCT checks that every needle has a kind and a mapping, which no existing validator does :: reuse-receipt: 4fedbecc4e14e5a5 :: search: rs-9ff2becfc4
REUSE-OUTCOME 4fedbecc4e14e5a5 :: rs-9ff2becfc4 :: WROTE_NEW checks that every needle has a kind and a mapping, which no existing validator does :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#7.9-ph0s3

SEARCHED cosa.repo.coupling_census.in_population :: rs-383dad9dcc :: cosa.repo.gate_reachability.find_test_file_population :: UNRELATED :: walks the disk for test files, not git
SEARCHED cosa.repo.coupling_census.in_population :: rs-383dad9dcc :: lupin_mcp.fleet_cap_admission.admit :: UNRELATED :: fleet admission control
SEARCHED cosa.repo.coupling_census.in_population :: rs-383dad9dcc :: lupin_mcp.session_spawner.spawn_sessions :: UNRELATED :: starts sessions
SEARCHED cosa.repo.coupling_census.in_population :: rs-383dad9dcc :: cosa.rest.routers.tasks.query_tasks :: UNRELATED :: a task-store query endpoint
SEARCHED cosa.repo.coupling_census.in_population :: rs-383dad9dcc :: cosa.utils.checked_hash_pyc._in_scope :: RELATED :: an in-scope test for pyc rewriting, owned roots rather than vendored names
RULING cosa.repo.coupling_census.in_population :: DISTINCT drops a path with any of exactly three directory names (.venv, node_modules, site-packages) and nothing else; symindex skipped() would also drop SKIP_SUFFIXES files and change the stated population :: reuse-receipt: 1fa57c013fa8d776 :: search: rs-383dad9dcc
REUSE-OUTCOME 1fa57c013fa8d776 :: rs-383dad9dcc :: WROTE_NEW drops a path with any of exactly three directory names (.venv, node_modules, site-packages) and nothing else; symindex skipped() would also drop SKIP_SUFFIXES files and change the stated population :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#7.9-ph0s3

SEARCHED cosa.repo.coupling_census.is_code :: rs-8761fa2ff2 :: cosa.rest.routers.notifications.notify_user :: UNRELATED :: a notification endpoint
SEARCHED cosa.repo.coupling_census.is_code :: rs-8761fa2ff2 :: cosa.repo.coupling_census.render :: UNRELATED :: the renderer in this file, which calls is_code
SEARCHED cosa.repo.coupling_census.is_code :: rs-8761fa2ff2 :: cosa.agents.presentation_generator.orchestrator.PresentationOrchestratorAgent._ingest_async :: UNRELATED :: ingests documents for a presentation
SEARCHED cosa.repo.coupling_census.is_code :: rs-8761fa2ff2 :: cosa.rest.v2.source_document.validate_source_documents :: UNRELATED :: validates a request's source documents
SEARCHED cosa.repo.coupling_census.is_code :: rs-8761fa2ff2 :: cosa.repo.doc_lint.claim_judge.history_destinations_missing :: UNRELATED :: checks history-note destinations in a lint report
RULING cosa.repo.coupling_census.is_code :: DISTINCT separates production code from tests, documents, history and backup copies; the existing is_test_path variants judge tests only :: reuse-receipt: e55f08a1376ee415 :: search: rs-8761fa2ff2
REUSE-OUTCOME e55f08a1376ee415 :: rs-8761fa2ff2 :: WROTE_NEW separates production code from tests, documents, history and backup copies; the existing is_test_path variants judge tests only :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#7.9-ph0s3

SEARCHED cosa.repo.coupling_census.scan :: rs-ae70edd899 :: cosa.repo.coupling_census.run :: UNRELATED :: the caller of scan
SEARCHED cosa.repo.coupling_census.scan :: rs-ae70edd899 :: cosa.rest.podcast_proxy.check_source :: UNRELATED :: checks a scope path for a podcast source
SEARCHED cosa.repo.coupling_census.scan :: rs-ae70edd899 :: lupin_cli.claude_code.hooks.lib.commit_scope_guard._staged_paths :: UNRELATED :: lists staged paths
SEARCHED cosa.repo.coupling_census.scan :: rs-ae70edd899 :: lupin_cli.claude_code.hooks.lib.heartbeat_hold.classify_hold_file :: UNRELATED :: classifies a hold file
SEARCHED cosa.repo.coupling_census.scan :: rs-ae70edd899 :: cosa.repo.coupling_census.render :: UNRELATED :: the renderer in this file
RULING cosa.repo.coupling_census.scan :: DISTINCT one case-sensitive pass of fixed strings over many needles; reuse_search.git_grep is case-insensitive and takes one term, which would blur needles such as PROJECT = "lupin" :: reuse-receipt: d69eb10f8ac1ab6b :: search: rs-ae70edd899
REUSE-OUTCOME d69eb10f8ac1ab6b :: rs-ae70edd899 :: WROTE_NEW one case-sensitive pass of fixed strings over many needles; reuse_search.git_grep is case-insensitive and takes one term, which would blur needles such as PROJECT = "lupin" :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#7.9-ph0s3

SEARCHED cosa.repo.coupling_census.check_controls :: rs-c60e3186ae :: cosa.rest.routers.notifications.notify_user :: UNRELATED :: a notification endpoint
SEARCHED cosa.repo.coupling_census.check_controls :: rs-c60e3186ae :: lupin_mcp.session_spawner.spawn_sessions :: UNRELATED :: starts sessions
SEARCHED cosa.repo.coupling_census.check_controls :: rs-c60e3186ae :: lupin_mcp.reuse_needset.first_thousand.control_stage_live :: RELATED :: a live control for the reuse needset: plants decoys and asks a judge; it checks a different pipeline
SEARCHED cosa.repo.coupling_census.check_controls :: rs-c60e3186ae :: lupin_mcp.session_spawner.dismiss_sessions :: UNRELATED :: reaps sessions
SEARCHED cosa.repo.coupling_census.check_controls :: rs-c60e3186ae :: lupin_app.main.lifespan :: UNRELATED :: server startup
RULING cosa.repo.coupling_census.check_controls :: DISTINCT asserts the first hit of a needle in a file is at a known line; positive_control.run_control plants records in a pool, which is a different control :: reuse-receipt: 77704f03c3e5e23f :: search: rs-c60e3186ae
REUSE-OUTCOME 77704f03c3e5e23f :: rs-c60e3186ae :: WROTE_NEW asserts the first hit of a needle in a file is at a known line; positive_control.run_control plants records in a pool, which is a different control :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#7.9-ph0s3

SEARCHED cosa.repo.coupling_census.render :: rs-e469decc9a :: cosa.repo.coupling_census.run :: UNRELATED :: the caller of render
SEARCHED cosa.repo.coupling_census.render :: rs-e469decc9a :: lupin_mcp.session_spawner.default_fleet_gate :: UNRELATED :: fleet gate
SEARCHED cosa.repo.coupling_census.render :: rs-e469decc9a :: cosa.agents.deep_research.seed_context.read_seed_documents :: UNRELATED :: reads seed documents
SEARCHED cosa.repo.coupling_census.render :: rs-e469decc9a :: cosa.rest.routers.arbiter._live_fleet_counts :: UNRELATED :: counts live sessions
SEARCHED cosa.repo.coupling_census.render :: rs-e469decc9a :: lupin_cli.claude_code.hooks.register_session.main :: UNRELATED :: session registration hook
RULING cosa.repo.coupling_census.render :: DISTINCT builds the census table from hits and the population line; the doc_lint and directory_analyzer reporters format other data :: reuse-receipt: 12d8ed12a862641a :: search: rs-e469decc9a
REUSE-OUTCOME 12d8ed12a862641a :: rs-e469decc9a :: WROTE_NEW builds the census table from hits and the population line; the doc_lint and directory_analyzer reporters format other data :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#7.9-ph0s3

SEARCHED cosa.repo.coupling_census.run :: rs-12f39e6cf0 :: cosa.rest.routers.notifications.notify_user :: UNRELATED :: a notification endpoint
SEARCHED cosa.repo.coupling_census.run :: rs-12f39e6cf0 :: cosa.repo.directory_analyzer.report_formatter.DirectoryReportFormatter.format_markdown :: UNRELATED :: formats line-of-code statistics
SEARCHED cosa.repo.coupling_census.run :: rs-12f39e6cf0 :: cosa.agents.deep_research.cli.save_report_with_frontmatter :: UNRELATED :: saves a research report
SEARCHED cosa.repo.coupling_census.run :: rs-12f39e6cf0 :: cosa.agents.shared.report_writer.ReportWriter.write :: UNRELATED :: writes an agent report file
SEARCHED cosa.repo.coupling_census.run :: rs-12f39e6cf0 :: cosa.repo.directory_analyzer.analyzer.quick_smoke_test :: UNRELATED :: a smoke test
RULING cosa.repo.coupling_census.run :: DISTINCT wires listing, scanning, the controls and rendering into one census; no existing function does this job :: reuse-receipt: df42ec3de13547b5 :: search: rs-12f39e6cf0
REUSE-OUTCOME df42ec3de13547b5 :: rs-12f39e6cf0 :: WROTE_NEW wires listing, scanning, the controls and rendering into one census; no existing function does this job :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#7.9-ph0s3

SEARCHED cosa.repo.coupling_census.main :: rs-7cdfe429ef :: cosa.rest.routers.notifications.notify_user :: UNRELATED :: a notification endpoint
SEARCHED cosa.repo.coupling_census.main :: rs-7cdfe429ef :: cosa.agents.podcast_generator.orchestrator.PodcastOrchestratorAgent.from_saved_script :: UNRELATED :: loads a saved podcast script
SEARCHED cosa.repo.coupling_census.main :: rs-7cdfe429ef :: cosa.agents.runtime_argument_expeditor.expeditor.RuntimeArgumentExpeditor._build_request_context :: UNRELATED :: builds an expeditor request
SEARCHED cosa.repo.coupling_census.main :: rs-7cdfe429ef :: cosa.repo.coupling_census.run :: UNRELATED :: the function main calls
SEARCHED cosa.repo.coupling_census.main :: rs-7cdfe429ef :: cosa.repo.cli_common.add_common_output_args :: UNRELATED :: adds output flags to other repo tools' parsers; this tool has one flag
RULING cosa.repo.coupling_census.main :: DISTINCT the command line of this census, with exit 1 and a message when a control fails :: reuse-receipt: 3b2d91e6ad57eb9e :: search: rs-7cdfe429ef
REUSE-OUTCOME 3b2d91e6ad57eb9e :: rs-7cdfe429ef :: WROTE_NEW the command line of this census, with exit 1 and a message when a control fails :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#7.9-ph0s3

SEARCHED cosa.repo.coupling_census.ControlFailed :: rs-22812407b4 :: lupin_mcp.session_spawner.spawn_sessions :: UNRELATED :: starts sessions
SEARCHED cosa.repo.coupling_census.ControlFailed :: rs-22812407b4 :: cosa.rest.routers.tasks._apply_transition_under_lock :: UNRELATED :: task transition
SEARCHED cosa.repo.coupling_census.ControlFailed :: rs-22812407b4 :: cosa.rest.routers.websocket.websocket_queue_endpoint :: UNRELATED :: a websocket endpoint
SEARCHED cosa.repo.coupling_census.ControlFailed :: rs-22812407b4 :: cosa.rest.task_approval_settings.refusal_for_pull :: UNRELATED :: a task-approval refusal
SEARCHED cosa.repo.coupling_census.ControlFailed :: rs-22812407b4 :: cosa.rest.routers.notifications.notify_user :: UNRELATED :: a notification endpoint
RULING cosa.repo.coupling_census.ControlFailed :: DISTINCT a named exception for a failed positive control, so main can refuse on it and not on any ValueError :: reuse-receipt: 5b828e7ca8b6886e :: search: rs-22812407b4
REUSE-OUTCOME 5b828e7ca8b6886e :: rs-22812407b4 :: WROTE_NEW a named exception for a failed positive control, so main can refuse on it and not on any ValueError :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#7.9-ph0s3

## Reuse review: code-health settings reader (row 7ba187b5, step ph1-s1)

The settings reader first carried its own `load_registry`. The lookup showed `cosa.rest.job_registry.load_registry( root )` already reads and validates `src/conf/job-registry.json`, so the reader now takes that function's result and defines no loader of its own. The other sixteen definitions are ruled distinct below; `read_positive_int` and `check_relative` share a rule with `reuse_shadow._read_positive` and `reader_rig_run.check_prefix` but differ in the error they raise and in naming the key.

RULING cosa.repo.code_health_settings.CodeHealthSettingError :: DISTINCT a bare ValueError subclass whose message names an INI key; directory_analyzer ConfigurationError is a tool-specific error with config_path, field and value attributes :: reuse-receipt: c4c96d69e2dec5b3 :: search: rs-f82c6dec4a
REUSE-OUTCOME c4c96d69e2dec5b3 :: rs-f82c6dec4a :: WROTE_NEW a bare ValueError subclass whose message names an INI key; directory_analyzer ConfigurationError is a tool-specific error with config_path, field and value attributes :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.repo_key :: DISTINCT builds the new per-repo key names in one place; no shared builder exists, the scope registry writes its path and prefix keys as inline f-strings :: reuse-receipt: fc0caee76223be6c :: search: rs-847715be79
REUSE-OUTCOME fc0caee76223be6c :: rs-847715be79 :: WROTE_NEW builds the new per-repo key names in one place; no shared builder exists, the scope registry writes its path and prefix keys as inline f-strings :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.read_text :: DISTINCT reads through ConfigurationManager.get with silent=True and returns stripped text; librarian_tick.read_value reads the INI file fresh from disk and returns None :: reuse-receipt: 70328114ada66d43 :: search: rs-b4acce9bbe
REUSE-OUTCOME 70328114ada66d43 :: rs-b4acce9bbe :: WROTE_NEW reads through ConfigurationManager.get with silent=True and returns stripped text; librarian_tick.read_value reads the INI file fresh from disk and returns None :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.read_entries :: DISTINCT a plain strip-and-drop-blanks comma split of one key; parse_declared_managers also dedupes and drops the star entry :: reuse-receipt: 3768617800ffb64b :: search: rs-cfc50c5ce5
REUSE-OUTCOME 3768617800ffb64b :: rs-cfc50c5ce5 :: WROTE_NEW a plain strip-and-drop-blanks comma split of one key; parse_declared_managers also dedupes and drops the star entry :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.read_positive_int :: DISTINCT same positive-whole-number rule as reuse_shadow._read_positive, which reads the disk and raises CandidateError with a code; this reads ConfigurationManager and raises an error that names the key :: reuse-receipt: 463c8fced8df781e :: search: rs-26dcda1b8e
REUSE-OUTCOME 463c8fced8df781e :: rs-26dcda1b8e :: WROTE_NEW same positive-whole-number rule as reuse_shadow._read_positive, which reads the disk and raises CandidateError with a code; this reads ConfigurationManager and raises an error that names the key :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.check_relative :: DISTINCT same absolute-or-dotdot test as reader_rig_run.check_prefix, which raises RunRefused with no key name; this names the key and is reused by two readers :: reuse-receipt: 0c5d4cc061704180 :: search: rs-b714bb6139
REUSE-OUTCOME 0c5d4cc061704180 :: rs-b714bb6139 :: WROTE_NEW same absolute-or-dotdot test as reader_rig_run.check_prefix, which raises RunRefused with no key name; this names the key and is reused by two readers :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.index_languages :: DISTINCT reads and validates the optional language list against py, ts and dart; IndexSpec holds already-resolved roots :: reuse-receipt: f4aec24502f2b651 :: search: rs-64ae37a822
REUSE-OUTCOME f4aec24502f2b651 :: rs-64ae37a822 :: WROTE_NEW reads and validates the optional language list against py, ts and dart; IndexSpec holds already-resolved roots :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.relative_paths :: DISTINCT a per-key wrapper that reads a list of repo-relative directories and runs check_relative on each; no other symbol reads such a list from the INI :: reuse-receipt: af7c335f168901aa :: search: rs-e085c244f9
REUSE-OUTCOME af7c335f168901aa :: rs-e085c244f9 :: WROTE_NEW a per-key wrapper that reads a list of repo-relative directories and runs check_relative on each; no other symbol reads such a list from the INI :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.index_exclude :: DISTINCT reads the configured skip names and refuses a path separator; spec.skipped tests one path against skip names :: reuse-receipt: f29f7ecf0f01fa24 :: search: rs-5349375084
REUSE-OUTCOME f29f7ecf0f01fa24 :: rs-5349375084 :: WROTE_NEW reads the configured skip names and refuses a path separator; spec.skipped tests one path against skip names :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.wiki_dir :: DISTINCT reads one optional relative path key and returns None when blank; no other reader covers the wiki directory key :: reuse-receipt: 76a159aeb0718b60 :: search: rs-f826cef18b
REUSE-OUTCOME 76a159aeb0718b60 :: rs-f826cef18b :: WROTE_NEW reads one optional relative path key and returns None when blank; no other reader covers the wiki directory key :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.filed_title_prefix :: DISTINCT adds a bracketed upper-case repo name default on top of read_text for one key; no other symbol resolves a filed-row title prefix :: reuse-receipt: 08cefb911dca5eb8 :: search: rs-b44f067a87
REUSE-OUTCOME 08cefb911dca5eb8 :: rs-b44f067a87 :: WROTE_NEW adds a bracketed upper-case repo name default on top of read_text for one key; no other symbol resolves a filed-row title prefix :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.duplicate_check_ceiling :: DISTINCT a one-line wrapper that binds the ceiling key to read_positive_int, so no logic is repeated :: reuse-receipt: 9072d19e65c54006 :: search: rs-13fe490223
REUSE-OUTCOME 9072d19e65c54006 :: rs-13fe490223 :: WROTE_NEW a one-line wrapper that binds the ceiling key to read_positive_int, so no logic is repeated :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.jev_token_limit :: DISTINCT a one-line wrapper that binds the Jev token limit key to read_positive_int, so no logic is repeated :: reuse-receipt: 5b5926aa0f964384 :: search: rs-1a8967c407
REUSE-OUTCOME 5b5926aa0f964384 :: rs-1a8967c407 :: WROTE_NEW a one-line wrapper that binds the Jev token limit key to read_positive_int, so no logic is repeated :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.data_subdir :: DISTINCT validates one configured folder name with a default and a key-naming error; docs_files._safe_upload_name cleans an upload name and raises HTTP 400 :: reuse-receipt: b7b808b29150086e :: search: rs-359d2e0da4
REUSE-OUTCOME b7b808b29150086e :: rs-359d2e0da4 :: WROTE_NEW validates one configured folder name with a default and a key-naming error; docs_files._safe_upload_name cleans an upload name and raises HTTP 400 :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.repo_settings :: DISTINCT assembles the six optional per-repo settings into one dict from this file's readers; no existing aggregator reads these keys :: reuse-receipt: 06162257a261cccf :: search: rs-6da0101146
REUSE-OUTCOME 06162257a261cccf :: rs-6da0101146 :: WROTE_NEW assembles the six optional per-repo settings into one dict from this file's readers; no existing aggregator reads these keys :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.registry_repo_names :: DISTINCT derives repo names from the job-registry jobs, defaulting to lupin; symindex.paths.registered_repo_names lists repos from the INI external repos key :: reuse-receipt: 33c6ec441564c732 :: search: rs-266ff92ce5
REUSE-OUTCOME 33c6ec441564c732 :: rs-266ff92ce5 :: WROTE_NEW derives repo names from the job-registry jobs, defaulting to lupin; symindex.paths.registered_repo_names lists repos from the INI external repos key :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

RULING cosa.repo.code_health_settings.name_mismatches :: DISTINCT compares a registered name to the fleet data folder name and calls fleet_data_root, so the worktree-to-main rule is not re-derived :: reuse-receipt: 2e232146ad501898 :: search: rs-08457a253f
REUSE-OUTCOME 2e232146ad501898 :: rs-08457a253f :: WROTE_NEW compares a registered name to the fleet data folder name and calls fleet_data_root, so the worktree-to-main rule is not re-derived :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s1

## Reuse review: Jev ledger sync and drift check (row b3e013ec, step ph1-s2)

RULING lupin_mcp.reuse_ledger_sync.LedgerDrift :: DISTINCT a bare Exception subclass raised when the ledger limit differs from the INI key; LedgerUnreadable is for a missing or damaged ledger and AccountLimitReached is for a run that does not fit, so neither can mean drift :: reuse-receipt: 53335df7080fb17c :: search: rs-3cb70b70cf
REUSE-OUTCOME 53335df7080fb17c :: rs-3cb70b70cf :: WROTE_NEW a bare Exception subclass raised when the ledger limit differs from the INI key; LedgerUnreadable is for a missing or damaged ledger and AccountLimitReached is for a run that does not fit, so neither can mean drift :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s2

RULING lupin_mcp.reuse_ledger_sync.check_drift :: DISTINCT compares AccountLedger.limit_tokens() with an INI value and raises LedgerDrift naming the key and both numbers; no existing symbol compares the two, and secret_drift.check_key_drift compares key-file hashes :: reuse-receipt: a5266bebf2ffc7bb :: search: rs-21de09d4a1
REUSE-OUTCOME a5266bebf2ffc7bb :: rs-21de09d4a1 :: WROTE_NEW compares AccountLedger.limit_tokens() with an INI value and raises LedgerDrift naming the key and both numbers; no existing symbol compares the two, and secret_drift.check_key_drift compares key-file hashes :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s2

RULING lupin_mcp.reuse_ledger_sync.sync :: DISTINCT the one command that wraps AccountLedger.create and set_limit, which only the run scripts call today; it calls both and adds the create, set or unchanged decision :: reuse-receipt: 1a1f139864eeea32 :: search: rs-6fa5b88e0d
REUSE-OUTCOME 1a1f139864eeea32 :: rs-6fa5b88e0d :: WROTE_NEW the one command that wraps AccountLedger.create and set_limit, which only the run scripts call today; it calls both and adds the create, set or unchanged decision :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s2

RULING lupin_mcp.reuse_ledger_sync.repo_root :: DISTINCT maps a registered repo name to its checkout path, lupin to the project root and others to their `external repo <name> path` key; _resolve_project_root belongs to the session spawner and reads the projects folder, and _registry_container_paths lists container paths without names :: reuse-receipt: c9c87d925c0a71bc :: search: rs-fa26d98abc
REUSE-OUTCOME c9c87d925c0a71bc :: rs-fa26d98abc :: WROTE_NEW maps a registered repo name to its checkout path, lupin to the project root and others to their `external repo <name> path` key; _resolve_project_root belongs to the session spawner and reads the projects folder, and _registry_container_paths lists container paths without names :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s2

RULING lupin_mcp.reuse_ledger_sync.check_repo :: DISTINCT composes jev_token_limit, repo_root, ledger_path and check_drift into the start-of-run check for one repo; each part is reused and no existing function joins them :: reuse-receipt: 5f76c253b159d3ea :: search: rs-7e99568542
REUSE-OUTCOME 5f76c253b159d3ea :: rs-7e99568542 :: WROTE_NEW composes jev_token_limit, repo_root, ledger_path and check_drift into the start-of-run check for one repo; each part is reused and no existing function joins them :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s2

RULING lupin_mcp.reuse_ledger_sync.main :: DISTINCT a two-verb command line (sync, check) with three exit codes, 0 ok, 1 drift and 2 refused; run_cli returns only 0 or 2 and cannot separate drift from a refusal, so it was not reused :: reuse-receipt: 090844e8b855494d :: search: rs-4c68a5a910
REUSE-OUTCOME 090844e8b855494d :: rs-4c68a5a910 :: WROTE_NEW a two-verb command line (sync, check) with three exit codes, 0 ok, 1 drift and 2 refused; run_cli returns only 0 or 2 and cannot separate drift from a refusal, so it was not reused :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s2

RULING lupin_mcp.reuse_tools._refuse_drifted_ledger :: DISTINCT an adapter that calls reuse_ledger_sync.check_repo for the repo's own ledger before a packed run and turns LedgerDrift into ReuseError LEDGER_DRIFT; it skips a missing ledger so begin_run still refuses it as before :: reuse-receipt: c0bbb5bbb36ef985 :: search: rs-2ba294c1e1
REUSE-OUTCOME c0bbb5bbb36ef985 :: rs-2ba294c1e1 :: WROTE_NEW an adapter that calls reuse_ledger_sync.check_repo for the repo's own ledger before a packed run and turns LedgerDrift into ReuseError LEDGER_DRIFT; it skips a missing ledger so begin_run still refuses it as before :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s2

## Reuse review: B-AC6 negative control (row 383be1d4, step ph1-s14)

`check_registry_names( registry, config )` composes the two readers step 1 added. `registry_repo_names` lists the repos with a row, and `name_mismatches` compares each name to its checkout's directory name. The one thing it adds is the join: it reads each repo's `external repo <name> path` key, refuses a repo with no path, and refuses an empty registry so the check cannot pass on nothing. It raises `CodeHealthSettingError`, naming every failing repo.

SEARCHED cosa.repo.code_health_settings.check_registry_names :: rs-b6052eaced :: cosa.rest.routers._scope_registry.build_scope_registry :: UNRELATED :: builds the doc-viewer scope map and drops a scope whose path is missing on disk; this check must fail on a missing path
SEARCHED cosa.repo.code_health_settings.check_registry_names :: rs-b6052eaced :: lupin_arbiter_app.fleet_arbiter_loop._registry_container_paths :: RELATED :: returns the configured paths without their names, and a name with no path drops out silently

RULING cosa.repo.code_health_settings.check_registry_names :: EXTEND cosa.repo.code_health_settings.name_mismatches :: reuse-receipt: a0e97d596ca2d49f :: search: rs-b6052eaced

REUSE-OUTCOME a0e97d596ca2d49f :: rs-b6052eaced :: EXTENDED cosa.repo.code_health_settings.name_mismatches :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s14

RULING cosa.memory.embedding_provider.EmbeddingProvider.read_info :: DISTINCT reads the whole info body pinned to the FastAPI server with the FastAPI key; _describe_engines_via_http reads only the engines block, from the model server, with its own key and config timeout :: reuse-receipt: ac764d07031009eb :: search: rs-6ba420a8d7
REUSE-OUTCOME ac764d07031009eb :: rs-6ba420a8d7 :: WROTE_NEW reads the whole info body pinned to the FastAPI server with the FastAPI key; _describe_engines_via_http reads only the engines block, from the model server, with its own key and config timeout :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#7.10-ph1s9

RULING cosa.repo.symindex.spec.detected_spec :: DISTINCT the old body of spec_for moved unchanged so spec_for can layer the INI override on it; no other function builds an IndexSpec from a root :: reuse-receipt: a4dc54e9cc11ff5c :: search: rs-38aa26aabc
REUSE-OUTCOME a4dc54e9cc11ff5c :: rs-38aa26aabc :: WROTE_NEW the old body of spec_for moved unchanged so spec_for can layer the INI override on it; no other function builds an IndexSpec from a root :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.2-ph1s4

RULING cosa.repo.symindex.spec.configured_dirs :: DISTINCT turns relative INI entries into existing directories and refuses a missing one naming the key; resolve_within_root follows symlinks for a served file and check_relative only judges the text :: reuse-receipt: 7031b99265e99cd5 :: search: rs-fe1284e345
REUSE-OUTCOME 7031b99265e99cd5 :: rs-fe1284e345 :: WROTE_NEW turns relative INI entries into existing directories and refuses a missing one naming the key; resolve_within_root follows symlinks for a served file and check_relative only judges the text :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.2-ph1s4

RULING cosa.repo.symindex.spec.override_spec :: DISTINCT applies the four index keys to a detected IndexSpec field by field; spec_for only calls it and no other function rewrites roots by language :: reuse-receipt: 2999a1ea969ea180 :: search: rs-becd524660
REUSE-OUTCOME 2999a1ea969ea180 :: rs-becd524660 :: WROTE_NEW applies the four index keys to a detected IndexSpec field by field; spec_for only calls it and no other function rewrites roots by language :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.2-ph1s4

MUTATION-ARM 2026-11-11 ph1-s4 (C-AC3, one-time): detached worktree at a5f30efe0 after purge-pycache; baseline 36 passed over four spec test files; the anchor `skip   = frozenset( settings[ "index_exclude" ] ) or detected.skip_parts` matched once and replaced by `skip   = detected.skip_parts` (spec.py sha 63456487cb08 to 370ee9513318); 4 of 36 failed, all in test_symindex_spec_settings.py, first test_exclude_names_replace_the_skip_set_and_a_blank_key_keeps_it on its `== frozenset( { "rnd", "generated" } )` assertion; after `git checkout HEAD` the sha read 63456487cb08 again and 36 passed.

RULING cosa.repo.symindex.spec.check_module_base :: DISTINCT refuses a configured Python source set whose dirs all lie under src/ when module_base is the repo root; _src_root in import_origin finds a checkout's src directory from a module file and refuses nothing :: reuse-receipt: e28ac31764647f6e :: search: rs-bb74ff8565
REUSE-OUTCOME e28ac31764647f6e :: rs-bb74ff8565 :: WROTE_NEW refuses a configured Python source set whose dirs all lie under src/ when module_base is the repo root; _src_root in import_origin finds a checkout's src directory from a module file and refuses nothing :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.2-ph1s5

## Reuse review: duplicate-check ceiling from the INI (row 98615d7a, step ph1-s3)

`resolve_ceiling` is the one new definition. The lookup's nearest symbols are `code_health_settings.read_positive_int` and `duplicate_check_ceiling`, which `resolve_ceiling` calls for the key itself; it adds only the rule that a hand-run `--ceiling` or `--cap` wins.

RULING lupin_mcp.duplicate_check_daily.resolve_ceiling :: DISTINCT applies the command-line precedence (a given ceiling or cap wins) and otherwise calls code_health_settings.duplicate_check_ceiling for the lupin key; that wrapper reads the key and has no flag rule :: reuse-receipt: f570e484e03b91a3 :: search: rs-0021280a4c
REUSE-OUTCOME f570e484e03b91a3 :: rs-0021280a4c :: WROTE_NEW applies the command-line precedence (a given ceiling or cap wins) and otherwise calls code_health_settings.duplicate_check_ceiling for the lupin key; that wrapper reads the key and has no flag rule :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s3

## Reuse review: what reinstall_command prints for the ceiling (row 6ea1421d, step ph1-s13)

`reinstall_command` printed no limit after the ceiling moved to the INI, so it said nothing about where the ceiling is. `ceiling_note` is the one new definition: it names the key and never prints a flag or a literal that could go stale. The lookup found nothing that words such a note.

RULING lupin_mcp.duplicate_check_daily.ceiling_note :: DISTINCT builds the sentence that names the INI key holding the ceiling, with its current value or a blank warning; no existing symbol words that note, and the settings reader it calls only returns the number :: reuse-receipt: aeb9f0c563c38835 :: search: rs-e7e9277ef1
REUSE-OUTCOME aeb9f0c563c38835 :: rs-e7e9277ef1 :: WROTE_NEW builds the sentence that names the INI key holding the ceiling, with its current value or a blank warning; no existing symbol words that note, and the settings reader it calls only returns the number :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s13

## Reuse review: shared xml_models field validators (row 2448ae19, follow-up 0b936194)

The xml_models files repeated two checks inline: turn the None that an empty tag parses to into an empty string, and refuse an empty field. The lookups found only those copies, plus unrelated one-field checks elsewhere. The two helpers replace the copies and each model keeps its own pydantic validator method.

RULING cosa.agents.io_models.field_validators.none_to_empty :: DISTINCT the one shared helper for the None-to-empty-string rule that about a dozen xml_models validators each wrote inline (calculator, crud_for_dataframes, prediction_engine, notification_proxy, dm_quality_judge, dm_compression, dm_tutor, runtime_argument_expeditor, io_models); it takes a keep-none tuple for the required fields, and no shared helper existed :: reuse-receipt: 38345de50a38e379 :: search: rs-20e211e88c
REUSE-OUTCOME 38345de50a38e379 :: rs-20e211e88c :: WROTE_NEW the one shared helper for the None-to-empty-string rule that about a dozen xml_models validators each wrote inline (calculator, crud_for_dataframes, prediction_engine, notification_proxy, dm_quality_judge, dm_compression, dm_tutor, runtime_argument_expeditor, io_models); it takes a keep-none tuple for the required fields, and no shared helper existed :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-xmlvalidators

RULING cosa.agents.io_models.field_validators.require_nonempty :: DISTINCT the one shared strip-and-refuse-empty check that about a dozen io_models, dm_compression and dm_tutor validators each wrote inline, with the message passed in and an option to return the value unstripped; no shared helper existed, and notification_models.message_not_whitespace is a single-field validator in another package; duplicate_check.config.is_empty only answers a yes or no and raises nothing :: reuse-receipt: da25cb98b31e02f9 :: search: rs-61a9a9ffba
REUSE-OUTCOME da25cb98b31e02f9 :: rs-61a9a9ffba :: WROTE_NEW the one shared strip-and-refuse-empty check that about a dozen io_models, dm_compression and dm_tutor validators each wrote inline, with the message passed in and an option to return the value unstripped; no shared helper existed, and notification_models.message_not_whitespace is a single-field validator in another package :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-xmlvalidators

## Reuse review: shared CostEstimate.add_usage (row 2448ae19, follow-up 78431d50)

RULING cosa.agents.shared.bounded_cc_client.BoundedCCCostEstimate.add_usage :: DISTINCT one copy of the token tally and the Opus-or-Sonnet price estimate, moved from the podcast and presentation CostEstimate classes; CostTracker.record_usage builds a per-call UsageRecord from a model-to-tier table with cache pricing and a budget check, and MockCostEstimate.add_usage adds no cost, so neither fits :: reuse-receipt: aaab35a80d157580 :: search: rs-237e4dbad6
REUSE-OUTCOME aaab35a80d157580 :: rs-237e4dbad6 :: WROTE_NEW one copy of the token tally and the Opus-or-Sonnet price estimate, moved from the podcast and presentation CostEstimate classes; CostTracker.record_usage builds a per-call UsageRecord from a model-to-tier table with cache pricing and a budget check, and MockCostEstimate.add_usage adds no cost, so neither fits :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-costestimate

RULING cosa.agents.shared.bounded_cc_client.BoundedCCCostEstimate.price_pair :: DISTINCT picks the Opus or Sonnet per-million-token price pair by a substring of the model name, so add_usage can share one cost formula; CostTracker._calculate_cost looks a model up in MODEL_NAME_TO_TIER and adds cache pricing, which these clients do not use :: reuse-receipt: e7d50a8dadcd0213 :: search: rs-9550b2aeca
REUSE-OUTCOME e7d50a8dadcd0213 :: rs-9550b2aeca :: WROTE_NEW picks the Opus or Sonnet per-million-token price pair by a substring of the model name, so add_usage can share one cost formula; CostTracker._calculate_cost looks a model up in MODEL_NAME_TO_TIER and adds cache pricing, which these clients do not use :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-costestimate

RULING cosa.agents.presentation_generator.api_client.CostEstimate.price_pair :: DISTINCT overrides the base price_pair to add a Haiku tier that only the presentation client prices, and defers to the base for every other name; the base method is the one it extends :: reuse-receipt: a8e8b71259524924 :: search: rs-7047f9a841
REUSE-OUTCOME a8e8b71259524924 :: rs-7047f9a841 :: WROTE_NEW overrides the base price_pair to add a Haiku tier that only the presentation client prices, and defers to the base for every other name; the base method is the one it extends :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-costestimate

## Reuse review: one persona memento-slug list (row 2448ae19, follow-up 78431d50)

`respin_wake_check.persona_slugs` and `register_session._persona_slugs` each built the same list of slugs a persona's mementos might be filed under. `memento_slugs` is the one new definition, in `lupin_mcp.persona_normalization`, the stdlib-only module both packages may import. The hook name is now an alias for it, and the arbiter function wraps it in a frozenset. The lookup's nearest symbols are the two old copies, then `persona_slug` and `canonical_persona_key`, which return one slug. `board_sweep.persona_slug` is a hook-library variant and stays separate.

RULING lupin_mcp.persona_normalization.memento_slugs :: DISTINCT returns the accent-folded slug first and the naive slug after it, where persona_slug and canonical_persona_key return a single slug and extending them would change the contract of the DM-topic and store-key callers; it is the moved body of the two copies, not a third :: reuse-receipt: 8b5a876a33056852 :: search: rs-a15d1cdce2
REUSE-OUTCOME 8b5a876a33056852 :: rs-a15d1cdce2 :: WROTE_NEW returns the accent-folded slug first and the naive slug after it, where persona_slug and canonical_persona_key return a single slug and extending them would change the contract of the DM-topic and store-key callers; it is the moved body of the two copies, not a third :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-mementoslugs

### Reuse review: stop-flag setters and agent __init__ copies (row 2448ae19, follow-ups 78431d50)

Section anchor `6.1-agent-init-and-stop`. Both rulings are on existing code, so no REUSE-OUTCOME line is owed.

RULING cosa.agents.test_fix_expediter.orchestrator.TFEOrchestrator.request_stop :: DISTINCT only one real twin exists, PresentationOrchestratorAgent.request_stop, which also prints under debug; the stop methods of deep_research, podcast and swe_team set their own states and return results, and deep_research also cancels its sub-tasks, and BFE goes through AgenticJobBase.request_cancel :: reuse-receipt: 494627436c81a85a :: search: rs-f679ff0c09

RULING cosa.agents.math_agent.MathAgent.__init__ :: DISTINCT each agent forwards the explicit 12-argument signature to AgentBase.__init__ and then builds its own prompt placeholder and attributes, and sharing the forward needs kwargs that hide the signature; the one repeated fragment is the seven-tag response list in MathAgent and DateAndTimeAgent, which a constant could share but which is not an __init__ copy :: reuse-receipt: 837207f3cdfb93a3 :: search: rs-72e02143ed

RULING cosa.agents.base_llm_client.collect_stream_text :: DISTINCT one consumer of a streamed reply that the three clients' own loops are now thin callers of; CompletionStreamingContext.stream_text produces the text and does not consume it :: reuse-receipt: a15559bedf7c7241 :: search: rs-a9592152ec
REUSE-OUTCOME a15559bedf7c7241 :: rs-a9592152ec :: WROTE_NEW one consumer of a streamed reply that the three clients' own loops are now thin callers of; CompletionStreamingContext.stream_text produces the text and does not consume it :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#diff

## Reuse review: code-health data folder (row 6fd6fc0c, step ph1-s12)

SEARCHED cosa.repo.code_health_settings.data_dir :: rs-6325c24278 :: cosa.rest.task_approval_settings.refusal_for_admission :: UNRELATED :: a task-approval refusal
SEARCHED cosa.repo.code_health_settings.data_dir :: rs-6325c24278 :: lupin_app.main.lifespan :: UNRELATED :: server start-up
SEARCHED cosa.repo.code_health_settings.data_dir :: rs-6325c24278 :: cosa.memory.solution_manager_factory.SolutionSnapshotManagerFactory.create_from_config_manager :: UNRELATED :: builds a solution-snapshot manager
SEARCHED cosa.repo.code_health_settings.data_dir :: rs-6325c24278 :: cosa.memory.solution_manager_factory.SolutionSnapshotManagerFactory.create_manager :: UNRELATED :: builds a solution-snapshot manager by type
SEARCHED cosa.repo.code_health_settings.data_dir :: rs-6325c24278 :: cosa.rest.routers.speech.stream_tts_elevenlabs :: UNRELATED :: streams speech

RULING cosa.repo.code_health_settings.data_dir :: DISTINCT joins fleet_data_root and the code health data subdir key, so every code-health job resolves one folder; symindex.paths.data_dir does the same join for the reuse-review key and raises CandidateError, and the two folders do not move together :: reuse-receipt: a92e08d48a04c6a9 :: search: rs-6325c24278
REUSE-OUTCOME a92e08d48a04c6a9 :: rs-6325c24278 :: WROTE_NEW joins fleet_data_root and the code health data subdir key, so every code-health job resolves one folder; symindex.paths.data_dir does the same join for the reuse-review key and raises CandidateError, and the two folders do not move together :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s12

SEARCHED lupin_mcp.duplicate_check_status.subdir_of :: rs-02748ecbc3 :: lupin_mcp.duplicate_check_daily.run :: UNRELATED :: runs the daily check
SEARCHED lupin_mcp.duplicate_check_status.subdir_of :: rs-02748ecbc3 :: lupin_mcp.duplicate_check_daily.main :: UNRELATED :: the daily check's command line
SEARCHED lupin_mcp.duplicate_check_status.subdir_of :: rs-02748ecbc3 :: lupin_mcp.duplicate_check_daily.announce :: UNRELATED :: announces a run's result

RULING lupin_mcp.duplicate_check_status.subdir_of :: DISTINCT names the code-health folder from the runs folder's own path, so the evidence label needs no ConfigurationManager and follows whatever folder data_dir gave; code_health_settings.data_subdir reads the INI key :: reuse-receipt: b22aa880ab7236eb :: search: rs-02748ecbc3
REUSE-OUTCOME b22aa880ab7236eb :: rs-02748ecbc3 :: WROTE_NEW names the code-health folder from the runs folder's own path, so the evidence label needs no ConfigurationManager and follows whatever folder data_dir gave; code_health_settings.data_subdir reads the INI key :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-ph1s12

## Reuse review: one fenced-block reader for three renderers (row 2448ae19, follow-up adf50584)

RULING cosa.agents.presentation_generator.renderers.fenced_block.extract_fenced_block :: DISTINCT reads the first fenced block of a reply, labelled or unlabelled, and returns None when no fence closes so each renderer can run its own fallback; MultiModalMunger._extract_string_from_backticked_llm_output needs the label, catches everything and returns the raw reply, label_prep.unfence only strips a fence that wraps the whole reply and never returns None, and rescue_code_using_tick_tick_tick_syntax needs a python fence at both ends and returns XML line tags :: reuse-receipt: 043bc9b6f90c0e6d :: search: rs-c9abb4614b
REUSE-OUTCOME 043bc9b6f90c0e6d :: rs-c9abb4614b :: WROTE_NEW reads the first fenced block of a reply, labelled or unlabelled, and returns None when no fence closes so each renderer can run its own fallback; the munger helper needs the label and returns the raw reply on failure, and label_prep.unfence only strips a fence that wraps the whole reply :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-fencedblock

RULING cosa.agents.io_models.utils.json_fields.json_or_empty :: DISTINCT reads a JSON list or object out of a model field and answers an empty one for blank, malformed or wrong-kind text; _loads_or fails loudly on corruption, and _parse_json_or_none and _json_carried_in_a_string answer None :: reuse-receipt: 6319a50c42c99851 :: search: rs-1eadc743e4
REUSE-OUTCOME 6319a50c42c99851 :: rs-1eadc743e4 :: WROTE_NEW reads a JSON list or object out of a model field and answers an empty one for blank, malformed or wrong-kind text; _loads_or fails loudly on corruption, and _parse_json_or_none and _json_carried_in_a_string answer None :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-jsonfields

RULING cosa.agents.shared.diagnosis_json.fallback_diagnosis_fields :: DISTINCT the one copy of the fields both expediters gave their low-confidence fallback, moved out of BFEOrchestrator._fallback_diagnosis and TFEOrchestrator._fallback_diagnosis, which now call it; nothing else builds these fields :: reuse-receipt: fad83144188fd605 :: search: rs-3fd1cdee95
REUSE-OUTCOME fad83144188fd605 :: rs-3fd1cdee95 :: WROTE_NEW the one copy of the fields both expediters gave their low-confidence fallback, moved out of BFEOrchestrator._fallback_diagnosis and TFEOrchestrator._fallback_diagnosis, which now call it; nothing else builds these fields :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-fallbackfields

### Reuse review: the dated-slug path of the four writers (row 2448ae19, follow-up adf50584)

Measured 2026-11-11 at 1fa51d68f, by calling each writer's own slug code on the same nine inputs. The plan, report, presentation and podcast writers disagree on five of them. Folding them into one helper would rename files.

| Input | Plan (5 words) | Report (6 words) | Presentation (5 words) | Podcast (50 characters) |
|---|---|---|---|---|
| `state-of-the-art plan` | `stateoftheart-plan` | `state-of-the-art-plan` | `state-of-the-art-plan` | `state-of-the-art-plan` |
| `a_b c` | `ab-c` | `a-b-c` | `ab-c` | `ab-c` |
| a tab or newline inside | words split | words split | words glued | the tab stays in the name |
| `--x--` | `x` | `x` | `--x--` | `x` |
| empty or `!!!` | `unknown-fix` | `unknown` | `untitled` | empty slug |

Each writer also dates its file differently: the plan uses the day, the report and presentation use `YYYY.MM.DD-at-HH:MM-zone`, and the podcast uses `YYYY.MM.DD-HHMMSS`. The one real finding is that the podcast slug keeps a tab or newline in the file name, because its filter keeps whitespace and replaces only spaces.

RULING cosa.agents.shared.report_writer.ReportWriter._sanitize_slug :: DISTINCT the plan, report, presentation and podcast slugs differ on hyphens, underscores, whitespace, word count and fallback, so one helper would rename files; the dated prefixes also differ :: reuse-receipt: ee74000c2fcea0a3 :: search: rs-384945a220

## Reuse review: one comma-list reader (row 2448ae19, follow-up adf50584)

RULING cosa.utils.csv_text.split_csv :: DISTINCT the one reader of an operator-typed comma list that strips each entry, drops blanks and can lowercase; the nearest hits are the copies it replaces or callers of it (read_entries, parse_languages_arg), parse_permitted_stores returns a set with its own normalisation, and parse_declared_managers also drops the star entry and dedupes by a normalised key :: reuse-receipt: 5d354c90e6ef2ac7 :: search: rs-08eb98b4ba
REUSE-OUTCOME 5d354c90e6ef2ac7 :: rs-08eb98b4ba :: WROTE_NEW the one reader of an operator-typed comma list that strips each entry, drops blanks and can lowercase; the nearest hits are the copies it replaces or callers of it (read_entries, parse_languages_arg), parse_permitted_stores returns a set with its own normalisation, and parse_declared_managers also drops the star entry and dedupes by a normalised key :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-csvsplit

## Reuse review: one answers-response parser (row 2448ae19, follow-up adf50584)

RULING lupin_mcp.cosa_voice_mcp._parse_answers_response :: DISTINCT the one reader of a choice or batch notification's JSON answers with a label for the warning: an empty value gives empty answers, a non-object JSON value is wrapped under answers, and text that is not JSON is kept under response; the nearest hits fail differently, PredictionEngine._parse_mc_decision_value returns None, _parse_batch_decision_value returns the raw string, ScriptMatcherResponse.get_answers_dict returns an empty dict, and CRUDIntent._parse_json_field returns an empty dict, and none of them wraps a non-object value or logs a warning :: reuse-receipt: 3e6c797350a85ae2 :: search: rs-7fc1acf98e
REUSE-OUTCOME 3e6c797350a85ae2 :: rs-7fc1acf98e :: WROTE_NEW the one reader of a choice or batch notification's JSON answers with a label for the warning: an empty value gives empty answers, a non-object JSON value is wrapped under answers, and text that is not JSON is kept under response; the nearest hits fail differently, PredictionEngine._parse_mc_decision_value returns None, _parse_batch_decision_value returns the raw string, ScriptMatcherResponse.get_answers_dict returns an empty dict, and CRUDIntent._parse_json_field returns an empty dict, and none of them wraps a non-object value or logs a warning :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-answersparser

### Reuse review: the research CLI pipeline against the orchestrator (row 2448ae19, follow-up 78431d50)

Measured 2026-11-11 at 642a616f2, by running `cli.run_research` and `ResearchOrchestratorAgent.do_all_async` side by side. Both ran against one fake model: a three-topic plan, topic 1 failing with `error_max_turns`, nobody answering the gates. The probe is not checked in.

| What | `run_research` (cli.py) | `do_all_async` (orchestrator.py) |
|---|---|---|
| Model calls, in order | json clarification, json planning, 3 research, 1 synthesis | lead clarification, lead planning, 3 research, 1 synthesis, then a feedback ask |
| Topics in flight at once | 1 (max in flight 1) | all of them, with no cap (3 in flight in the three-topic probe) |
| The failed topic | dropped before synthesis, which never sees it; the report ends with a "Skipped topics" section naming `t1`; every topic failing raises | kept as a finding with confidence 0.0, the gap `Research could not be completed` and the text `Research failed: error_max_turns`, so synthesis is given it; the probe's fake synthesis returned fixed text, so what a real report shows of that gap is not measured |
| A login expiry | aborts the run | swallowed into the same 0.0 finding |
| Asks | none when `no_confirm`; tick-boxes for a document run | one plan gate, always asked (1 ask measured), and one draft-feedback ask (1 ask measured) |
| Clarification answer | appended to the query | read and then discarded (`# TODO: Process clarification response in Phase 2`) |
| Search cache, rate-limit partial report, cancel checkpoints, budget error | present | absent; it has stop and pause flags and a revise pass instead |
| Result shape | JSON dicts | `SubagentFinding` and `ResearchPlan` models |

One thing the two share: for the same query `get_planning_prompt` builds the identical 1231-character prompt on both paths, so the prompt is not a difference.

Production reach, from `git grep`: `run_research` has three callers (`job.py`, `chained_pipeline_state.py`, `cli.main`). The orchestrator has none outside its tests, and the import in `cli.py` is unused. The orchestrator's own header says it is reserved and must stay until product intent is confirmed. So folding the two would change what a run does: its parallelism, how it treats a failed topic and when it asks.

RULING cosa.agents.deep_research.cli.run_research :: DISTINCT the research CLI pipeline runs topics one at a time, drops a failed topic and names it in the report, and asks nothing under `no_confirm`; the orchestrator runs them all at once, feeds a failed topic to synthesis as a 0.0-confidence finding and always asks twice; the orchestrator is not wired into production, so there is no live duplicate to remove :: reuse-receipt: 74b50b07022fc3f5 :: search: rs-e1c4efc1de
SEARCHED cosa.agents.deep_research.cli.run_research :: rs-e1c4efc1de :: cosa.agents.deep_research.orchestrator.ResearchOrchestratorAgent.do_all_async :: RELATED :: the same six phases in name, with the differences in the table above
SEARCHED cosa.agents.deep_research.cli.run_research :: rs-e1c4efc1de :: cosa.agents.deep_research.orchestrator.ResearchOrchestratorAgent._clarify_query_async :: RELATED :: calls `call_lead_agent` and falls back to no clarification, where the CLI calls `call_with_json_output`
SEARCHED cosa.agents.deep_research.cli.run_research :: rs-e1c4efc1de :: cosa.agents.deep_research.cli.main :: UNRELATED :: argument parsing and report saving around `run_research`

### Reuse review: four watcher loops against run_poll_loop (row 2448ae19, follow-up adf50584)

Measured 2026-11-11 at 4e190c208, by running each loop's real `_loop` on a thread beside `run_poll_loop`, with a three-second tick and a fake sweep. The probe is not checked in.

| What | `_loop` of follow_through, task_chase, turn_age, self_respin | `run_poll_loop` |
|---|---|---|
| Time from `stop()` to the thread ending | 0.0 s, because the nap is `Event.wait( timeout )` | 2.7 s, because the nap is `clock.sleep( interval_seconds )` |
| Where the pause length comes from | `_tick_seconds()` or `_interval_seconds()`, asked once per cycle (3 times over 3 sweeps), so an INI edit applies on the next cycle | one number the caller passes in, read once |
| An error out of a sweep | `du.print_banner` on stdout; self_respin calls its own `_log_skip` | `log_fn( "poll_error", error=... )` |
| What one guard covers | one `sweep_once`; self_respin puts `sweep_once` and `record_once` inside the same guard | one `poll_once` |
| Where it lives | `cosa` (needs the full app venv) | `lupin_arbiter_app`, standard library only, for the light :8001 venv |

`run_poll_loop` has three users today (`context_pressure_writer`, `health_watcher`, `job_alert_watcher`), all inside `lupin_arbiter_app`. The four loops above share one more thing with each other: each class already gets its thread start and stop from `StoppableDaemonMixin`, which calls `_loop`.

Folding the four onto `run_poll_loop` would change what they do: a stop would wait up to one tick (60 s for turn_age's default) where it now returns at once, an INI change to the tick would stop applying until restart, and the error line would move from stdout to a `log_fn` the four classes do not have. Avoiding those would mean changing `run_poll_loop` for its three existing users.

RULING cosa.rest.follow_through_escalation_watcher.FollowThroughEscalationWatcher._loop :: DISTINCT it naps with `Event.wait` so a stop ends the thread at once and re-reads the tick each cycle, while `run_poll_loop` sleeps the whole interval after a stop and takes one fixed number; it also reports a failed sweep on stdout, not through `log_fn` :: reuse-receipt: dc9d4b086201e9a1 :: search: rs-0492d2ae9f
SEARCHED cosa.rest.follow_through_escalation_watcher.FollowThroughEscalationWatcher._loop :: rs-0492d2ae9f :: cosa.agents.heartbeat_arbiter.turn_age_watchdog.TurnAgeWatchdog._loop :: RELATED :: the same wait-then-sweep loop, ruled with it below
SEARCHED cosa.rest.follow_through_escalation_watcher.FollowThroughEscalationWatcher._loop :: rs-0492d2ae9f :: cosa.rest.job_persistence.mark_interrupted_jobs :: UNRELATED :: marks jobs interrupted at start-up and runs no loop

RULING cosa.rest.task_chase_consumer.TaskChaseConsumer._loop :: DISTINCT it naps with `Event.wait` so a stop ends the thread at once and re-reads the interval each cycle, while `run_poll_loop` sleeps the whole interval after a stop and takes one fixed number; it also reports a failed sweep on stdout, not through `log_fn` :: reuse-receipt: 2070fce70d6ead24 :: search: rs-287ade8960
SEARCHED cosa.rest.task_chase_consumer.TaskChaseConsumer._loop :: rs-287ade8960 :: cosa.agents.heartbeat_arbiter.turn_age_watchdog.TurnAgeWatchdog._loop :: RELATED :: the same wait-then-sweep loop, ruled with it
SEARCHED cosa.rest.task_chase_consumer.TaskChaseConsumer._loop :: rs-287ade8960 :: cosa.rest.follow_through_escalation_watcher.FollowThroughEscalationWatcher._loop :: RELATED :: the same wait-then-sweep loop, ruled with it

RULING cosa.agents.heartbeat_arbiter.turn_age_watchdog.TurnAgeWatchdog._loop :: DISTINCT it naps with `Event.wait` so a stop ends the thread at once and re-reads the tick each cycle, while `run_poll_loop` sleeps the whole interval after a stop and takes one fixed number; it also reports a failed sweep on stdout, not through `log_fn` :: reuse-receipt: 5b997c63f58a7409 :: search: rs-015083eaed
SEARCHED cosa.agents.heartbeat_arbiter.turn_age_watchdog.TurnAgeWatchdog._loop :: rs-015083eaed :: cosa.rest.queue_consumer.start_todo_producer_run_consumer_thread :: UNRELATED :: starts the queue consumer thread and has no sweep or stop wait
SEARCHED cosa.agents.heartbeat_arbiter.turn_age_watchdog.TurnAgeWatchdog._loop :: rs-015083eaed :: lupin_mcp.session_spawner.dismiss_sessions :: UNRELATED :: reaps seats and runs no loop

RULING cosa.agents.heartbeat_arbiter.self_respin_observer.SelfRespinObserverLoop._loop :: DISTINCT it naps with `Event.wait` so a stop ends the thread at once and re-reads the tick each cycle, runs `sweep_once` and `record_once` inside one guard, and reports a failure through its own `_log_skip`, where `run_poll_loop` sleeps the whole interval after a stop, guards one `poll_once` and logs through `log_fn` :: reuse-receipt: 73ddd975e411d3d5 :: search: rs-00fad19630
SEARCHED cosa.agents.heartbeat_arbiter.self_respin_observer.SelfRespinObserverLoop._loop :: rs-00fad19630 :: lupin_arbiter_app.app.assemble_app :: UNRELATED :: builds the arbiter app and runs no loop
SEARCHED cosa.agents.heartbeat_arbiter.self_respin_observer.SelfRespinObserverLoop._loop :: rs-00fad19630 :: cosa.rest.websocket_manager.WebSocketManager.heartbeat_check :: UNRELATED :: one connection check, with no loop and no stop wait

### Reuse review: one prosody pattern helper (row 2448ae19, follow-up adf50584)

Census 2026-11-11 at e676edca9, by `git grep -F` for the marker regex over every tracked `src/*.py`: four hits. Three are the `*[note]*` marker pattern, in `state.py` (`_PROSODY_MARKER_PATTERN`, behind `extract_prosody_markers`), in `extract_prosody_from_text` and in `PodcastTTSClient._clean_text_for_tts`. The fourth is the segment-header pattern, a different regex. The two strippers differ only in the order of the trim and the whitespace collapse, which gives the same text for every input. `extract_prosody_from_text` has no production caller (its callers are tests and a smoke block); the TTS cleaner runs on every segment. Both now call one `strip_prosody_markers` in `state.py`, and a census test fails if a second copy of the pattern appears under `podcast_generator`.

RULING cosa.agents.podcast_generator.state.strip_prosody_markers :: DISTINCT the one remover of `*[note]*` markers, the other half of `extract_prosody_markers` on the same pattern; the nearest hits are the two copies it replaces (extract_prosody_from_text, which now calls it and the extractor, and the TTS cleaner), while the doc-lint and symindex whitespace helpers collapse spacing but know nothing of markers :: reuse-receipt: a965981a6a4d1d1d :: search: rs-f46a395912
SEARCHED cosa.agents.podcast_generator.state.strip_prosody_markers :: rs-f46a395912 :: cosa.agents.podcast_generator.tts_client.PodcastTTSClient._clean_text_for_tts :: SAME_JOB :: it held the second copy of the pattern; it now returns strip_prosody_markers( text )
SEARCHED cosa.agents.podcast_generator.state.strip_prosody_markers :: rs-f46a395912 :: cosa.agents.podcast_generator.prompts.script_generation.extract_prosody_from_text :: SAME_JOB :: it held the third copy; it now calls strip_prosody_markers and extract_prosody_markers
SEARCHED cosa.agents.podcast_generator.state.strip_prosody_markers :: rs-f46a395912 :: cosa.agents.podcast_generator.tts_client.PodcastTTSClient.generate_segment_audio :: RELATED :: calls the cleaner and nothing else here
SEARCHED cosa.agents.podcast_generator.state.strip_prosody_markers :: rs-f46a395912 :: cosa.agents.podcast_generator.state.quick_smoke_test :: UNRELATED :: a smoke block
SEARCHED cosa.agents.podcast_generator.state.strip_prosody_markers :: rs-f46a395912 :: cosa.agents.podcast_generator.prompts.script_generation.quick_smoke_test :: UNRELATED :: a smoke block
REUSE-OUTCOME a965981a6a4d1d1d :: rs-f46a395912 :: WROTE_NEW the one remover of `*[note]*` markers with whitespace collapsed, built on the pattern behind extract_prosody_markers and moved out of extract_prosody_from_text and PodcastTTSClient._clean_text_for_tts, which now call it :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-prosody

## Reuse review: scheduler repo key (row a24acda1, step ph1-s7)

`repo_of` was first written inside cron_generate. The lookup showed `code_health_settings.registry_repo_names` held the same expression inline, so `repo_of` moved beside it and both call it. `repo_parts` is the other new definition; its nearest symbols are its own caller `lines_for_job` and `reuse_ledger_sync.repo_root`, which resolves a checkout from an INI path key that does not exist for host cron.

RULING cosa.repo.code_health_settings.repo_of :: DISTINCT names the repo a registry job belongs to with lupin as the default; registry_repo_names repeated that expression inline and now calls it, so the default is written once :: reuse-receipt: 4378909477ec52ca :: search: rs-97a85188df
REUSE-OUTCOME 4378909477ec52ca :: rs-97a85188df :: WROTE_NEW names the repo a registry job belongs to with lupin as the default; registry_repo_names repeated that expression inline and now calls it, so the default is written once :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.2-ph1s7

RULING lupin_mcp.cron_generate.repo_parts :: DISTINCT works out what differs in a job's lines for another repo: its checkout, data folder, config assignment and --root flag; lines_for_job is its caller and reuse_ledger_sync.repo_root reads an INI path key that is an in-container path, which a host cron line cannot use :: reuse-receipt: 6c830efee3dc860d :: search: rs-1ebf609be3
REUSE-OUTCOME 6c830efee3dc860d :: rs-1ebf609be3 :: WROTE_NEW works out what differs in a job's lines for another repo: its checkout, data folder, config assignment and --root flag; lines_for_job is its caller and reuse_ledger_sync.repo_root reads an INI path key that is an in-container path, which a host cron line cannot use :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.2-ph1s7

## Reuse review: one container check (row 2448ae19, follow-up adf50584)

RULING cosa.utils.container_env.container_sentinel_set :: DISTINCT is_flag_on reads true, 1, yes or on, so it also accepts on, which the LUPIN_IN_CONTAINER sentinel never did; the other candidates parse a general boolean or read a docker env list :: reuse-receipt: 5bbf1a855ce26730 :: search: rs-16b84ca2ee
REUSE-OUTCOME 5bbf1a855ce26730 :: rs-16b84ca2ee :: WROTE_NEW the one reader of the LUPIN_IN_CONTAINER sentinel with its 1, true or yes word set, replacing the copy in worktree_reaper and the one in the test-suite job; is_flag_on accepts on as well, so reusing it would change which values count as a container :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-containerenv

RULING cosa.utils.container_env.running_in_container :: DISTINCT scripts.v2_eval.running_in_container reads only /.dockerenv in a standalone script, the hook-library session_bridge check must not import cosa, and stale-process-scan resolves a pid's container name from its cgroup :: reuse-receipt: 502981be6eef94fe :: search: rs-ad1ff29aeb
REUSE-OUTCOME 502981be6eef94fe :: rs-ad1ff29aeb :: WROTE_NEW the sentinel-or-/.dockerenv check, moved here from the test-suite job so the reaper and the job share one sentinel reader; the script copy checks the file only and the hook copy is kept separate because a hook must not import cosa :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-containerenv

### Reuse review: one JSONL file reader (row 2448ae19, follow-up adf50584)

Census 2026-11-11 at d8037019f, by reading every tracked `src/*.py` hit for `json.loads( line )` that loads a whole file into a list. Five readers had one behaviour: skip blank lines, parse each line, raise on a line that is not JSON. They are `labelled_pairs._read_jsonl`, `labelled_set_seeder.read_jsonl` (the two were byte-identical), the `rows` method of the reuse need-set rejection ledger in `stage_parts.py`, `duplicate_check_filing.read_pending` and `read_triaged`. The last three return an empty result for a missing file; the first two raise. `cosa.utils` held no such reader: `transcript_tail.tail_jsonl` reads from a byte offset and reports rotation.

`cosa.utils.jsonl_file.read_jsonl( path, missing_ok=False )` is the one reader. `read_pending` and `read_triaged` split lines with `str.splitlines`, which also cuts at U+2028; the helper reads the file by newline, so a record holding that character is no longer split.

Two readers share the shape and are left alone, run side by side on one file holding a valid line then `not json`, and on a missing file:

| What | `read_jsonl` | `attestation.read_records` | `analyze_arms.load_rows` |
|---|---|---|---|
| A line that is not JSON | `JSONDecodeError`, message `Expecting value: line 1 column 1`, with no file name or line number | `ValueError` naming `<file>:2` and saying the ledger is corrupt, not empty | `JSONDecodeError`, same message as `read_jsonl` |
| A missing file | `FileNotFoundError` (an empty list with `missing_ok`) | `[]` | `FileNotFoundError` |
| Imports | `cosa.utils` | `cosa.utils` | none from cosa; its header says the analysis logic imports no cosa, so the tests run in isolation |

Not folded, by their own contracts: `freeze_corpus.read_corpus_rows` counts unparseable lines instead of raising, `reuse_behaviour.read_refusals` skips lines that are not JSON objects, and `transcript_reader.read_transcript` in the hook library never raises and must not import cosa.

RULING cosa.utils.jsonl_file.read_jsonl :: DISTINCT the one reader of a whole JSON Lines file that skips blank lines, raises on a missing file or a line that is not JSON, and returns an empty list for a missing file when missing_ok is set; the nearest hits are the copies it replaces, while read_corpus_rows counts bad lines, read_refusals skips them and tail_jsonl reads from a byte offset :: reuse-receipt: e921ffbb22b7a824 :: search: rs-6fba458659
SEARCHED cosa.utils.jsonl_file.read_jsonl :: rs-6fba458659 :: cosa.agents.test_suite.attestation.read_records :: RELATED :: ruled below: a bad line raises a ValueError naming the file and line, which the ledger needs
SEARCHED cosa.utils.jsonl_file.read_jsonl :: rs-6fba458659 :: scripts.dm-experiment.analyze_arms.load_rows :: RELATED :: ruled below: a standalone script that imports nothing from cosa
SEARCHED cosa.utils.jsonl_file.read_jsonl :: rs-6fba458659 :: cosa.utils.transcript_tail.tail_jsonl :: RELATED :: reads new records from a byte offset and reports rotation
SEARCHED cosa.utils.jsonl_file.read_jsonl :: rs-6fba458659 :: cosa.rest.routers.notifications.notify_user :: UNRELATED :: a notification endpoint
SEARCHED cosa.utils.jsonl_file.read_jsonl :: rs-6fba458659 :: lupin_mcp.session_spawner.dismiss_sessions :: UNRELATED :: reaps seats
REUSE-OUTCOME e921ffbb22b7a824 :: rs-6fba458659 :: WROTE_NEW the one reader of a whole JSON Lines file that skips blank lines, raises on a missing file or a line that is not JSON, and returns an empty list for a missing file when missing_ok is set; the nearest hits are the copies it replaces, while read_corpus_rows counts bad lines, read_refusals skips them and tail_jsonl reads from a byte offset :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-jsonlreader

RULING cosa.agents.test_suite.attestation.read_records :: DISTINCT a bad line raises a ValueError naming the file and line and saying the ledger is corrupt, where read_jsonl raises a JSONDecodeError with neither, and the ledger exists to refuse a corrupt record loudly :: reuse-receipt: e921ffbb22b7a824 :: search: rs-6fba458659

RULING scripts.dm-experiment.analyze_arms.load_rows :: DISTINCT a standalone analysis script whose header says it imports no cosa so its tests run in isolation; it raises on a missing file and on a bad line, as read_jsonl does :: reuse-receipt: e921ffbb22b7a824 :: search: rs-6fba458659

### Reuse review: one bridge-scan iterator for the hook library (row 2448ae19, follow-up adf50584)

Census 2026-11-11 at e163d9d78, by `git grep` for a glob of `cc-*.json` (or the janitor's `BRIDGE_GLOB`) under `src/lupin_cli/claude_code/hooks/lib`: ten scans, eight of them the same three lines (glob the pattern, skip a name holding "buffer" or "listener"). Each then adds its own pid test and read, which differ, so the iterator stops at the listing. Eight call sites now use `sessions_dir.iter_bridge_paths`: seven in `session_bridge.py` (`find_session_by_id` with its mtime sort, `iter_live_bridges`, the dead-candidate scan, `find_active_speakerphone_sessions`, `prune_dead_persona_bridges`, `find_active_sessions`, `find_session_by_tmux`) and the one in `memento_verify_tick.py`.

Two scans are left as they were, because folding them would change what they do: the cwd fallback in `session_bridge._find_session_file` skips no name and sorts by mtime with a `stat()` in the sort key, so an unreadable file raises; `stale_buffer_janitor.list_bridge_live_hashes` skips no name and calls `stat()` inside a `try`. The census test pins both by name. Measured the same day, none of the 23 `cc-*.json` files in the live sessions directory has "buffer" or "listener" in its name (the sibling files end in `.jsonl`, `.log`, `.stderr` and `.spawn-lock`), so the skip guards names that do not occur today.

Outside the hook library, not touched here: `orphan_bridge_reaper._default_list_bridges` is the same listing, with the same two tokens, and already imports from this library; it is the one SAME_JOB hit and is a follow-up. `turn_age_watchdog`, three scans in `session_spawner` and two scripts also glob the pattern; I did not read them.

Verified: the 99 unit-test files that mention these functions give 2772 passed, 1 xfailed before and after. Removing the name skip fails two of the new tests, and putting one raw glob back fails the census.

RULING lupin_cli.claude_code.hooks.lib.sessions_dir.iter_bridge_paths :: DISTINCT the one lazy listing of bridge files under a sessions directory that skips buffer and listener names, with no pid test and no read; iter_live_bridges adds the pid test and the parse on top of it and now sits on it, while the nearest outside twin, the cosa reaper's _default_list_bridges, returns a list and checks that the directory exists :: reuse-receipt: 0b3a3dfd1c5323de :: search: rs-af054bab05
SEARCHED lupin_cli.claude_code.hooks.lib.sessions_dir.iter_bridge_paths :: rs-af054bab05 :: lupin_cli.claude_code.hooks.lib.session_bridge.iter_live_bridges :: RELATED :: yields ( path, data, all_ids ) after a pid test and a parse; now built on the iterator
SEARCHED lupin_cli.claude_code.hooks.lib.sessions_dir.iter_bridge_paths :: rs-af054bab05 :: cosa.agents.shared.orphan_bridge_reaper._default_list_bridges :: SAME_JOB :: lists cc-*.json minus the same two tokens; outside the hook library, so a follow-up
SEARCHED lupin_cli.claude_code.hooks.lib.sessions_dir.iter_bridge_paths :: rs-af054bab05 :: lupin_mcp.session_spawner._scan_persona_by_tmux_session :: UNRELATED :: not read in full; it globs the pattern itself and was outside the hook library
SEARCHED lupin_cli.claude_code.hooks.lib.sessions_dir.iter_bridge_paths :: rs-af054bab05 :: lupin_cli.claude_code.hooks.lib.cc_notification_listener.CCNotificationListener._buffer_message :: UNRELATED :: writes a notification buffer, not a bridge listing
REUSE-OUTCOME 0b3a3dfd1c5323de :: rs-af054bab05 :: WROTE_NEW the one lazy listing of bridge files that skips buffer and listener names, with no pid test and no read, which seven scans in session_bridge and one in memento_verify_tick now call :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-bridgescan

## Reuse review: one main-checkout resolver (row 2448ae19, follow-up adf50584)

RULING cosa.utils.main_checkout.main_checkout_of :: EXTEND lupin_mcp.session_spawner._main_checkout_of :: reuse-receipt: 0bb520fbda463712 :: search: rs-bad25d73e6
REUSE-OUTCOME 0bb520fbda463712 :: rs-bad25d73e6 :: EXTENDED lupin_mcp.session_spawner._main_checkout_of :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-maincheckout

RULING cosa.utils.main_checkout._run_git :: DISTINCT a plain subprocess.run wrapper for a read-only rev-parse; worktree_reaper._default_run sets BRANCH_GUARD_ALLOW=reaper, which this must not carry, and importing it would make a utils module depend on the agents package; the other candidates raise, return dicts, or run in another package :: reuse-receipt: 3b2f1e9d6880133f :: search: rs-375a327194
REUSE-OUTCOME 3b2f1e9d6880133f :: rs-375a327194 :: WROTE_NEW a plain subprocess.run wrapper without the branch-guard override of worktree_reaper._default_run, so a utils module does not import the agents package :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/01-cascade-revision-handoff.md#6.1-rungit

### Reuse follow-up: the reaper's bridge listing onto iter_bridge_paths (row 2448ae19, follow-up adf50584)

Cheech asked first whether cosa already imports from `lupin_cli.claude_code.hooks.lib`. Measured 2026-11-11 at ba2eaf45e by `git grep` over tracked non-test files under `src/cosa`: it does, from 53 import lines in 33 files. The reaper itself already imports `session_bridge` four times, inside its own function bodies. So the fold is allowed.

`orphan_bridge_reaper._default_list_bridges` was the SAME_JOB hit of search rs-af054bab05 (`SEARCHED` lines in the section on the hook-library iterator, above). It listed `cc-*.json` and dropped names holding "buffer" or "listener", the same rule, from a private `_NON_SESSION_BRIDGE_TOKENS`. It now returns `list( iter_bridge_paths( session_dir ) )` after the same existence check, and the private constant is gone. It stays a list because the sweep indexes and re-reads it. No new definition, so no new outcome line.

## Reuse review: onboarding command and code-health package (plan section 6.3, step 3, parts a and b)

The lookups ran on 4 December 2026. Each SEARCHED line names an entry of its receipt's shortlist. The two receipts with an empty shortlist each have one `none` line.
Two lookups changed the code. `run_command` (receipt b1413f05d7d31355) matched eight runners that capture text and never raise, so the command uses `functools.partial( subprocess.run, capture_output=True, text=True )` and defines nothing. `code_health.gate.main` (receipt 12063cd3aa9e610d) found `cli.run_linter` and `gate.staged_paths`, so the gate calls both. Its own `read_findings` and `staged_findings` are gone, and `run_linter` gains `words_root`, because an onboarded repo has no word list. `final_check` now calls `reuse_ledger_sync.check_repo`, from its receipt's shortlist.

SEARCHED lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: rs-2c2146173c :: lupin_mcp.fleet_cap_ini_io._replace_value_line :: RELATED :: does the write; write_text_to_disk is its public text door with a read-back
SEARCHED lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: rs-2c2146173c :: lupin_mcp.fleet_cap_ini_io.write_bool_to_disk :: RELATED :: the same door for true or false; it cannot write free text
SEARCHED lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: rs-2c2146173c :: lupin_mcp.fleet_cap_ini_io.write_int_to_disk :: RELATED :: the same door for a whole number; it cannot write free text
SEARCHED lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: rs-2c2146173c :: cosa.rest.routers.arbiter.put_fleet_size_cap :: UNRELATED :: an endpoint that writes the fleet cap through write_int_to_disk
SEARCHED lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: rs-2c2146173c :: lupin_mcp.fleet_cap_ini_io._key_pattern :: UNRELATED :: matches a defining line; used by the writer, writes nothing
SEARCHED lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: rs-2c2146173c :: lupin_mcp.fleet_cap_ini_io.locate_key :: UNRELATED :: finds a key's line; writes nothing
SEARCHED lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: rs-2c2146173c :: lupin_mcp.commons_archival.CommonsArchiver._atomic_rewrite :: UNRELATED :: rewrites a whole commons topic file, not one INI value
SEARCHED lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: rs-2c2146173c :: lupin_mcp.reap_memento._default_read_text :: UNRELATED :: reads a memento file
SEARCHED lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: rs-2c2146173c :: lupin_mcp.code_health_onboard.write_pairs :: UNRELATED :: a definition of this same change; it calls write_text_to_disk
SEARCHED lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: rs-2c2146173c :: lupin_mcp.config_write_lock.write_lock :: UNRELATED :: the lock the writer already takes
RULING lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: EXTEND lupin_mcp.fleet_cap_ini_io._replace_value_line :: reuse-receipt: 7bd00b7bc4b78e4e
REUSE-OUTCOME 7bd00b7bc4b78e4e :: rs-2c2146173c :: EXTENDED lupin_mcp.fleet_cap_ini_io._replace_value_line :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.write_atomically :: rs-1f3752d820 :: lupin_mcp.commons_archival.CommonsArchiver._atomic_rewrite :: RELATED :: the same steps for text, but a private method of the commons archiver
SEARCHED lupin_mcp.code_health_onboard.write_atomically :: rs-1f3752d820 :: cosa.utils.atomic_json.write_json_atomic :: RELATED :: atomic, but serialises data as JSON; the compose file is YAML text
SEARCHED lupin_mcp.code_health_onboard.write_atomically :: rs-1f3752d820 :: cosa.utils.util.write_string_to_file :: RELATED :: writes text, but not atomically
SEARCHED lupin_mcp.code_health_onboard.write_atomically :: rs-1f3752d820 :: lupin_mcp.self_respin_core._write_json_atomic :: UNRELATED :: JSON only, private
SEARCHED lupin_mcp.code_health_onboard.write_atomically :: rs-1f3752d820 :: cosa.research.preference_replay.archive_replay.save_state :: UNRELATED :: JSON checkpoint
SEARCHED lupin_mcp.code_health_onboard.write_atomically :: rs-1f3752d820 :: lupin_cli.claude_code.hooks.lib.session_bridge.atomic_write_json :: UNRELATED :: JSON only
SEARCHED lupin_mcp.code_health_onboard.write_atomically :: rs-1f3752d820 :: lupin_mcp.reuse_stage1._write_json :: UNRELATED :: JSON only, private
SEARCHED lupin_mcp.code_health_onboard.write_atomically :: rs-1f3752d820 :: scripts.lib.merge_cc_hooks._write_atomically :: UNRELATED :: JSON only, private, in a script
SEARCHED lupin_mcp.code_health_onboard.write_atomically :: rs-1f3752d820 :: cosa.repo.duplicate_check.proof.label_prep.save_doc :: UNRELATED :: JSON only
SEARCHED lupin_mcp.code_health_onboard.write_atomically :: rs-1f3752d820 :: cosa.agents.shared.worktree_straggler_tickets.write_state :: UNRELATED :: JSON sidecar
RULING lupin_mcp.code_health_onboard.write_atomically :: DISTINCT replaces a whole text file; the public atomic writers all take JSON data :: reuse-receipt: fdca90863c9a6102 :: search: rs-1f3752d820
REUSE-OUTCOME fdca90863c9a6102 :: rs-1f3752d820 :: WROTE_NEW replaces the whole text of the compose file and the registry; the JSON writers would re-escape the registry and cannot write YAML :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.compose_edit :: rs-e39c706755 :: none :: the receipt's shortlist is empty; the record_search candidates were read and none writes compose mounts
RULING lupin_mcp.code_health_onboard.compose_edit :: DISTINCT nothing else edits docker-compose.yml :: reuse-receipt: 0877ffee2e271596 :: search: rs-e39c706755
REUSE-OUTCOME 0877ffee2e271596 :: rs-e39c706755 :: WROTE_NEW copies the template repo's data mounts and search root in both servers of the compose file :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.last_key :: rs-af57bb379e :: cosa.utils.util.get_file_as_dictionary :: RELATED :: reads key and value lines into a dict, which loses the file order last_key needs
SEARCHED lupin_mcp.code_health_onboard.last_key :: rs-af57bb379e :: lupin_mcp.fleet_cap_ini_io._key_pattern :: RELATED :: matches one exact key at column 0; last_key matches by prefix and suffix
SEARCHED lupin_mcp.code_health_onboard.last_key :: rs-af57bb379e :: lupin_mcp.reap_memento._default_read_text :: UNRELATED :: reads a memento file
SEARCHED lupin_mcp.code_health_onboard.last_key :: rs-af57bb379e :: cosa.utils.util.get_file_as_source_code_with_line_numbers :: UNRELATED :: numbers lines for display
SEARCHED lupin_mcp.code_health_onboard.last_key :: rs-af57bb379e :: cosa.config.configuration_manager.ConfigurationManager._load_key_value_pairs_from_file :: UNRELATED :: loads a base section into a dict
SEARCHED lupin_mcp.code_health_onboard.last_key :: rs-af57bb379e :: lupin_mcp.self_respin_core._default_read_text :: UNRELATED :: reads a file or None
SEARCHED lupin_mcp.code_health_onboard.last_key :: rs-af57bb379e :: cosa.repo.doc_lint.text_rules.is_config_key_match :: UNRELATED :: a lint helper for INI lines in prose
SEARCHED lupin_mcp.code_health_onboard.last_key :: rs-af57bb379e :: lupin_mcp.fleet_cap_ini_io.find_definitions :: RELATED :: lists the lines of one exact key; last_key needs a prefix match
RULING lupin_mcp.code_health_onboard.last_key :: DISTINCT matches keys by prefix and suffix to find where new keys go :: reuse-receipt: 3ccdf197c2dcb93f :: search: rs-af57bb379e
REUSE-OUTCOME 3ccdf197c2dcb93f :: rs-af57bb379e :: WROTE_NEW names the last key with a given prefix, the anchor for keys a new repo adds; locate_key needs the exact key :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.new_rows :: rs-8b6b4d2b96 :: none :: the receipt's shortlist is empty; the record_search candidates were read and none writes registry rows
RULING lupin_mcp.code_health_onboard.new_rows :: DISTINCT no code copies registry rows for a new repo :: reuse-receipt: be98d82358b29f51 :: search: rs-8b6b4d2b96
REUSE-OUTCOME be98d82358b29f51 :: rs-8b6b4d2b96 :: WROTE_NEW copies the template repo's registry rows with the names changed :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.check_values :: rs-9bd2cabf21 :: cosa.repo.code_health_settings.read_text :: RELATED :: one of the readers check_values relies on, through repo_settings
SEARCHED lupin_mcp.code_health_onboard.check_values :: rs-9bd2cabf21 :: lupin_mcp.code_health_onboard.final_check :: UNRELATED :: a definition of this same change; it calls check_values
SEARCHED lupin_mcp.code_health_onboard.check_values :: rs-9bd2cabf21 :: cosa.repo.code_health_settings.repo_settings :: RELATED :: called by check_values; it skips the ceiling, cap, limit and owners, which check_values adds
SEARCHED lupin_mcp.code_health_onboard.check_values :: rs-9bd2cabf21 :: cosa.repo.symindex.librarian_tick.read_value :: UNRELATED :: reads one raw value from disk
SEARCHED lupin_mcp.code_health_onboard.check_values :: rs-9bd2cabf21 :: cosa.repo.code_health_settings.CodeHealthSettingError :: UNRELATED :: the error check_values catches
SEARCHED lupin_mcp.code_health_onboard.check_values :: rs-9bd2cabf21 :: cosa.repo.code_health_settings.read_required_text :: RELATED :: called by check_values for the owner and the manager
SEARCHED lupin_mcp.code_health_onboard.check_values :: rs-9bd2cabf21 :: lupin_mcp.reap_memento._default_read_text :: UNRELATED :: reads a memento file
SEARCHED lupin_mcp.code_health_onboard.check_values :: rs-9bd2cabf21 :: cosa.repo.code_health_settings.read_languages :: UNRELATED :: reached through repo_settings and duplicate_check_languages
SEARCHED lupin_mcp.code_health_onboard.check_values :: rs-9bd2cabf21 :: lupin_mcp.fleet_cap_ini_io.read_value_from_disk :: UNRELATED :: reads one raw value; validates nothing
SEARCHED lupin_mcp.code_health_onboard.check_values :: rs-9bd2cabf21 :: cosa.repo.code_health_settings.read_entries :: UNRELATED :: reached through repo_settings
RULING lupin_mcp.code_health_onboard.check_values :: DISTINCT calls the existing code_health_settings readers over values not yet written :: reuse-receipt: a3704f18775b2948 :: search: rs-9bd2cabf21
REUSE-OUTCOME a3704f18775b2948 :: rs-9bd2cabf21 :: WROTE_NEW runs the nine code_health_settings readers against planned values through a stand-in config :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.write_pairs :: rs-763d99b399 :: lupin_mcp.fleet_cap_ini_io.write_text_to_disk :: RELATED :: writes one key; write_pairs calls it once per key
SEARCHED lupin_mcp.code_health_onboard.write_pairs :: rs-763d99b399 :: lupin_mcp.fleet_cap_ini_io._replace_value_line :: UNRELATED :: reached through write_text_to_disk
SEARCHED lupin_mcp.code_health_onboard.write_pairs :: rs-763d99b399 :: lupin_mcp.fleet_cap_ini_io.write_bool_to_disk :: UNRELATED :: writes one true or false key
SEARCHED lupin_mcp.code_health_onboard.write_pairs :: rs-763d99b399 :: lupin_mcp.fleet_cap_ini_io.locate_key :: UNRELATED :: finds one key's line
SEARCHED lupin_mcp.code_health_onboard.write_pairs :: rs-763d99b399 :: lupin_mcp.fleet_cap_ini_io._key_pattern :: UNRELATED :: matches one defining line
SEARCHED lupin_mcp.code_health_onboard.write_pairs :: rs-763d99b399 :: cosa.config.configuration_manager.ConfigurationManager.exists :: UNRELATED :: asks whether a key exists in memory
SEARCHED lupin_mcp.code_health_onboard.write_pairs :: rs-763d99b399 :: lupin_mcp.fleet_cap_ini_io.find_definitions :: UNRELATED :: lists one key's lines
SEARCHED lupin_mcp.code_health_onboard.write_pairs :: rs-763d99b399 :: lupin_mcp.code_health_onboard.last_key :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.write_pairs :: rs-763d99b399 :: lupin_mcp.code_health_onboard.planned_values :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.write_pairs :: rs-763d99b399 :: lupin_mcp.code_health_onboard.write_atomically :: UNRELATED :: a definition of this same change
RULING lupin_mcp.code_health_onboard.write_pairs :: DISTINCT a loop over write_text_to_disk that keeps the keys in order :: reuse-receipt: a2a99f6215842a42 :: search: rs-763d99b399
REUSE-OUTCOME a2a99f6215842a42 :: rs-763d99b399 :: WROTE_NEW adds several keys in order, each after the one before, through write_text_to_disk :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.planned_values :: rs-833bbe32ea :: cosa.repo.code_health_settings.repo_key :: RELATED :: builds each key name; planned_values calls it
SEARCHED lupin_mcp.code_health_onboard.planned_values :: rs-833bbe32ea :: cosa.utils.util.get_name_value_pairs :: RELATED :: splits name=value texts but skips the first and refuses nothing; --set must refuse an unknown kind
SEARCHED lupin_mcp.code_health_onboard.planned_values :: rs-833bbe32ea :: cosa.rest.db.repositories.answer_meaning_repository._refuse_unknown :: UNRELATED :: refuses unknown answer labels in the database layer
SEARCHED lupin_mcp.code_health_onboard.planned_values :: rs-833bbe32ea :: lupin_mcp.code_health_onboard.plan :: UNRELATED :: a definition of this same change
RULING lupin_mcp.code_health_onboard.planned_values :: DISTINCT builds the key text from code_health_settings.repo_key and PER_REPO_KINDS :: reuse-receipt: cb848584af27c3a4 :: search: rs-833bbe32ea
REUSE-OUTCOME cb848584af27c3a4 :: rs-833bbe32ea :: WROTE_NEW works out the text of every per-repo key from the arguments, using repo_key :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.OnboardRefused :: rs-130e50e24e :: lupin_mcp.code_health_onboard.main :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.OnboardRefused :: rs-130e50e24e :: cosa.rest.v2.flow.AskFlow._refuse_bad_source_documents :: UNRELATED :: refuses a submit's source document
SEARCHED lupin_mcp.code_health_onboard.OnboardRefused :: rs-130e50e24e :: lupin_mcp.code_health_onboard.plan :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.OnboardRefused :: rs-130e50e24e :: cosa.rest.v2.flow.AskFlow._near_miss_source_document_key :: UNRELATED :: finds a misspelled argument key
SEARCHED lupin_mcp.code_health_onboard.OnboardRefused :: rs-130e50e24e :: lupin_mcp.reuse_needset.errors.NeedsetError.__init__ :: RELATED :: a coded error of another package; a code buys nothing for one refusal kind
SEARCHED lupin_mcp.code_health_onboard.OnboardRefused :: rs-130e50e24e :: lupin_mcp.reuse_harness.errors.HarnessError.__init__ :: RELATED :: a coded error of another package
SEARCHED lupin_mcp.code_health_onboard.OnboardRefused :: rs-130e50e24e :: cosa.repo.symindex.candidates.errors.CandidateError.__init__ :: RELATED :: a coded error of another package
SEARCHED lupin_mcp.code_health_onboard.OnboardRefused :: rs-130e50e24e :: lupin_mcp.podcast_for_rick._refusal :: UNRELATED :: builds an error dict for an MCP tool
SEARCHED lupin_mcp.code_health_onboard.OnboardRefused :: rs-130e50e24e :: cosa.rest.routers.docs_files._step :: UNRELATED :: turns an upload OSError into an HTTP error
SEARCHED lupin_mcp.code_health_onboard.OnboardRefused :: rs-130e50e24e :: lupin_mcp.reuse_refusals.not_checked :: UNRELATED :: prints a not-checked result for the reuse gates
RULING lupin_mcp.code_health_onboard.OnboardRefused :: DISTINCT the module's own refusal, caught by main :: reuse-receipt: 3482041c360878fb :: search: rs-130e50e24e
REUSE-OUTCOME 3482041c360878fb :: rs-130e50e24e :: WROTE_NEW the exception main turns into exit 1 before any write :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.plan :: rs-21594eca81 :: lupin_mcp.code_health_onboard.check_values :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.plan :: rs-21594eca81 :: lupin_mcp.code_health_onboard.main :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.plan :: rs-21594eca81 :: lupin_mcp.code_health_onboard.planned_values :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.plan :: rs-21594eca81 :: cosa.repo.code_health_settings.CodeHealthSettingError :: UNRELATED :: the readers' error, which check_values converts
SEARCHED lupin_mcp.code_health_onboard.plan :: rs-21594eca81 :: cosa.utils.seat_worktree._main_checkout_of :: RELATED :: a private copy of the main-checkout question; plan calls the public cosa.utils.main_checkout.main_checkout_of
SEARCHED lupin_mcp.code_health_onboard.plan :: rs-21594eca81 :: lupin_mcp.code_health_onboard.final_check :: UNRELATED :: a definition of this same change
RULING lupin_mcp.code_health_onboard.plan :: DISTINCT the onboarding's own checks and write list :: reuse-receipt: a88bb03cf49084b9 :: search: rs-21594eca81
REUSE-OUTCOME a88bb03cf49084b9 :: rs-21594eca81 :: WROTE_NEW checks every input and works out every write before the first one :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.apply :: rs-570a40ef16 :: lupin_mcp.code_health_onboard.plan :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.apply :: rs-570a40ef16 :: lupin_mcp.skeleton_crew._say :: UNRELATED :: prints one tagged line to stderr
SEARCHED lupin_mcp.code_health_onboard.apply :: rs-570a40ef16 :: lupin_mcp.code_health_onboard.main :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.apply :: rs-570a40ef16 :: lupin_mcp.reap_memento._default_read_text :: UNRELATED :: reads a memento file
SEARCHED lupin_mcp.code_health_onboard.apply :: rs-570a40ef16 :: lupin_mcp.fleet_operator_settings._say :: UNRELATED :: prints one tagged line to stderr
SEARCHED lupin_mcp.code_health_onboard.apply :: rs-570a40ef16 :: lupin_mcp.code_health_onboard.write_atomically :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.apply :: rs-570a40ef16 :: lupin_mcp.shadow_pending_reid.apply_plan :: RELATED :: applies a repair plan to queue files; another plan shape
RULING lupin_mcp.code_health_onboard.apply :: DISTINCT the onboarding's ordered writes :: reuse-receipt: 2a5e276182d058b2 :: search: rs-570a40ef16
REUSE-OUTCOME 2a5e276182d058b2 :: rs-570a40ef16 :: WROTE_NEW makes the planned writes in order through the existing writers, sync and installer :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.final_check :: rs-5aa1a41d78 :: lupin_mcp.code_health_onboard.check_values :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.final_check :: rs-5aa1a41d78 :: cosa.repo.code_health_settings.check_registry_names :: RELATED :: called by final_check
SEARCHED lupin_mcp.code_health_onboard.final_check :: rs-5aa1a41d78 :: cosa.repo.code_health_settings.name_mismatches :: RELATED :: called by plan before any write
SEARCHED lupin_mcp.code_health_onboard.final_check :: rs-5aa1a41d78 :: cosa.repo.code_health_settings.CodeHealthSettingError :: UNRELATED :: an error final_check lets through
SEARCHED lupin_mcp.code_health_onboard.final_check :: rs-5aa1a41d78 :: lupin_mcp.reuse_ledger_sync.check_repo :: RELATED :: the drift check; final_check now calls it in place of its own parse of the key
SEARCHED lupin_mcp.code_health_onboard.final_check :: rs-5aa1a41d78 :: lupin_mcp.fleet_cap_ini_io.read_value_from_disk :: UNRELATED :: the raw reader final_check feeds its stand-in config from
SEARCHED lupin_mcp.code_health_onboard.final_check :: rs-5aa1a41d78 :: lupin_mcp.reuse_ledger_sync.main :: UNRELATED :: the sync command line
RULING lupin_mcp.code_health_onboard.final_check :: DISTINCT composes check_values, check_registry_names and check_repo :: reuse-receipt: 43bd124d62240d1a :: search: rs-5aa1a41d78
REUSE-OUTCOME 43bd124d62240d1a :: rs-5aa1a41d78 :: WROTE_NEW reads the onboarded repo back through check_values, check_registry_names and reuse_ledger_sync.check_repo :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.code_health_onboard.main :: rs-2f54c6db11 :: lupin_mcp.code_health_onboard.plan :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.main :: rs-2f54c6db11 :: cosa.agents.utils.chained_cli.run_chained_cli :: RELATED :: a shared main for async research pipelines; onboarding has no pipeline
SEARCHED lupin_mcp.code_health_onboard.main :: rs-2f54c6db11 :: cosa.repo.labelling.errors.fail :: UNRELATED :: prints one labelling error
SEARCHED lupin_mcp.code_health_onboard.main :: rs-2f54c6db11 :: lupin_mcp.code_health_onboard.apply :: UNRELATED :: a definition of this same change
SEARCHED lupin_mcp.code_health_onboard.main :: rs-2f54c6db11 :: lupin_mcp.reuse_needset.stage_c.run_cli :: UNRELATED :: prints a needset stage's JSON
SEARCHED lupin_mcp.code_health_onboard.main :: rs-2f54c6db11 :: lupin_mcp.reuse_needset.forced_judge.run_cli :: UNRELATED :: prints a needset stage's JSON
SEARCHED lupin_mcp.code_health_onboard.main :: rs-2f54c6db11 :: lupin_mcp.reuse_needset.yield_trace.run_cli :: UNRELATED :: prints a needset stage's JSON
SEARCHED lupin_mcp.code_health_onboard.main :: rs-2f54c6db11 :: lupin_mcp.reuse_needset.first_thousand.exit_status :: UNRELATED :: maps a needset result to an exit code
SEARCHED lupin_mcp.code_health_onboard.main :: rs-2f54c6db11 :: lupin_mcp.reuse_needset.expansion_run.run_cli :: UNRELATED :: prints a needset stage's JSON
SEARCHED lupin_mcp.code_health_onboard.main :: rs-2f54c6db11 :: lupin_mcp.session_spawner.default_runner :: RELATED :: a runner that never raises, with a 30 second limit; main uses subprocess.run with captured text instead
RULING lupin_mcp.code_health_onboard.main :: DISTINCT the onboarding command line :: reuse-receipt: 14179cb5bfeb4e42 :: search: rs-2f54c6db11
REUSE-OUTCOME 14179cb5bfeb4e42 :: rs-2f54c6db11 :: WROTE_NEW the command line that runs plan, apply and final_check :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED code_health.gate.main :: rs-c6c08f5334 :: cosa.repo.doc_lint.gate.staged_paths :: SAME_JOB :: lists the staged, in-scope, undeleted files; gate.main uses it in place of its own filter
SEARCHED code_health.gate.main :: rs-c6c08f5334 :: cosa.repo.doc_lint.cli.run_linter :: SAME_JOB :: lints chosen files with --staged and --strict and reports unreadable files; gate.main calls it once per kind, with the new words_root argument
SEARCHED code_health.gate.main :: rs-c6c08f5334 :: cosa.repo.doc_lint.harness_cli.run_after_checks :: UNRELATED :: the doc-lint harness after its argument checks
SEARCHED code_health.gate.main :: rs-c6c08f5334 :: cosa.repo.doc_lint.gate.staged_entries :: RELATED :: the raw staged listing that staged_paths filters; gate.main reaches it through staged_paths
SEARCHED code_health.gate.main :: rs-c6c08f5334 :: cosa.repo.doc_lint.gate.staged_changes :: RELATED :: names and rename sources from staged_entries; gate.main needs only the in-scope names staged_paths gives
SEARCHED code_health.gate.main :: rs-c6c08f5334 :: lupin_cli.claude_code.hooks.lib.commit_scope_guard._staged_paths :: RELATED :: the commit scope guard's staged listing; it is unscoped and fails open, where the gate needs in-scope paths and must refuse on a git error
SEARCHED code_health.gate.main :: rs-c6c08f5334 :: cosa.repo.doc_lint.tool_runners.Unchecked :: RELATED :: Lupin's gate marks a check it could not make with this warning; gate.main reports the same state as exit code 2
SEARCHED code_health.gate.main :: rs-c6c08f5334 :: cosa.repo.doc_lint.comment_lint.tracked_paths :: UNRELATED :: lists tracked files, not staged ones
SEARCHED code_health.gate.main :: rs-c6c08f5334 :: cosa.repo.doc_lint.range_gate.run_gate :: RELATED :: runs Lupin's own commit gate in a worktree; gate.main runs the onboarded repo's linters
SEARCHED code_health.gate.main :: rs-c6c08f5334 :: cosa.repo.doc_lint.scope_gate.report :: UNRELATED :: prints the swept-scope report for the test-suite job
RULING code_health.gate.main :: EXTEND cosa.repo.doc_lint.cli.run_linter :: reuse-receipt: 12063cd3aa9e610d
REUSE-OUTCOME 12063cd3aa9e610d :: rs-c6c08f5334 :: EXTENDED cosa.repo.doc_lint.cli.run_linter :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3


Step 3c, the `:8000` per-repo gate job. Five lookups changed the code. `detached_copy` (receipt f4bc43ce32f341a6) found `source_at.ensure_worktree`, so `run_gate` calls it with `full_sha`. `remove_copy` and `reuse_data_dir` matched `duplicate_check_daily.release` and `symindex.paths.data_dir` body for body, so both are gone. `expand_repo_gates` became a `components` argument of `_expand_all`. The job and the door each had a gate reader; both are now `job.repo_merge_gates`.

SEARCHED cosa.agents.test_suite.repo_gates.RepoGateError :: rs-95f1094e17 :: cosa.agents.test_suite.repo_gates.run_gate :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.repo_gates.RepoGateError :: rs-95f1094e17 :: cosa.agents.test_suite.repo_gates.run_repo_command :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.repo_gates.RepoGateError :: rs-95f1094e17 :: lupin_mcp.reuse_merge_gate.main :: RELATED :: returns 3 for could-not-check from its own checks; it raises nothing the runner can catch by type
SEARCHED cosa.agents.test_suite.repo_gates.RepoGateError :: rs-95f1094e17 :: cosa.agents.test_suite.repo_gates.main :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.repo_gates.RepoGateError :: rs-95f1094e17 :: lupin_mcp.reuse_merge_gate.resolve_base :: RELATED :: returns None for no merge base; run_gate raises RepoGateError on that None
SEARCHED cosa.agents.test_suite.repo_gates.RepoGateError :: rs-95f1094e17 :: scripts.stale-seat-scan._git :: UNRELATED :: runs git and returns its status
SEARCHED cosa.agents.test_suite.repo_gates.RepoGateError :: rs-95f1094e17 :: lupin_mcp.reuse_merge_gate._git :: UNRELATED :: runs git and returns its status
SEARCHED cosa.agents.test_suite.repo_gates.RepoGateError :: rs-95f1094e17 :: cosa.repo.branch_analyzer.exceptions.GitCommandError :: RELATED :: a failed git command with its output; the runner's refusals are a gate not listed, a command that cannot split, no merge base
SEARCHED cosa.agents.test_suite.repo_gates.RepoGateError :: rs-95f1094e17 :: cosa.repo.doc_lint.tool_runners.Unchecked :: RELATED :: a warning for a check the commit gate could not make; the runner reports the same state as exit code 3
SEARCHED cosa.agents.test_suite.repo_gates.RepoGateError :: rs-95f1094e17 :: cosa.repo.branch_analyzer.exceptions.GitCommandError.__init__ :: RELATED :: the constructor of GitCommandError, same reason
RULING cosa.agents.test_suite.repo_gates.RepoGateError :: DISTINCT the per-repo gate runner's could-not-check error :: reuse-receipt: e4e3b68dc63a6a98 :: search: rs-95f1094e17
REUSE-OUTCOME e4e3b68dc63a6a98 :: rs-95f1094e17 :: WROTE_NEW the error main turns into exit code 3 :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.repo_gates.summary :: rs-7e548ccb25 :: cosa.agents.swe_team.test_runner._parse_pytest_summary :: RELATED :: reads a pytest summary; this one writes the job's block
SEARCHED cosa.agents.test_suite.repo_gates.summary :: rs-7e548ccb25 :: cosa.repo.docker_smoke_report.summarize :: RELATED :: counts a junit file; the gates have no junit
SEARCHED cosa.agents.test_suite.repo_gates.summary :: rs-7e548ccb25 :: cosa.agents.test_suite.job.TestSuiteJob._parse_junit_xml :: RELATED :: the job's reader for pytest suites
SEARCHED cosa.agents.test_suite.repo_gates.summary :: rs-7e548ccb25 :: lupin_mcp.reuse_seeded_miss_e2e.summary_lines :: UNRELATED :: a table of a seeded-miss report
SEARCHED cosa.agents.test_suite.repo_gates.summary :: rs-7e548ccb25 :: cosa.agents.test_suite.job.TestSuiteJob._parse_node_tap_summary :: RELATED :: the job's reader for the TypeScript trailer
SEARCHED cosa.agents.test_suite.repo_gates.summary :: rs-7e548ccb25 :: cosa.repo.doc_lint.scope_gate.report :: RELATED :: prints findings and the same summary block for Lupin's doclint gate, fused with its findings; summary is the block alone
SEARCHED cosa.agents.test_suite.repo_gates.summary :: rs-7e548ccb25 :: cosa.utils.review_verdict.last_summary_counts :: UNRELATED :: reads pytest counts
SEARCHED cosa.agents.test_suite.repo_gates.summary :: rs-7e548ccb25 :: lupin_cli.notifications.test_notifications.NotificationTestSuite.print_summary :: UNRELATED :: prints a notification suite's results
SEARCHED cosa.agents.test_suite.repo_gates.summary :: rs-7e548ccb25 :: lupin_mcp.reuse_harness.run._verdict :: UNRELATED :: counts passing tests of a harness run
SEARCHED cosa.agents.test_suite.repo_gates.summary :: rs-7e548ccb25 :: cosa.agents.test_suite.job.TestSuiteJob._execute :: UNRELATED :: runs the suites
RULING cosa.agents.test_suite.repo_gates.summary :: DISTINCT writes the three summary lines the job parses :: reuse-receipt: 01b06bd67bcdb01f :: search: rs-7e548ccb25
REUSE-OUTCOME 01b06bd67bcdb01f :: rs-7e548ccb25 :: WROTE_NEW the summary block for a gate that is not pytest :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.repo_gates.run_doclint :: rs-406fb048d9 :: cosa.repo.doc_lint.cli.run_linter :: SAME_JOB :: lints the files with --changed and --strict; run_doclint calls it once per linter of code_health.gate.LINTERS
SEARCHED cosa.agents.test_suite.repo_gates.run_doclint :: rs-406fb048d9 :: cosa.agents.test_suite.repo_gates.run_gate :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.repo_gates.run_doclint :: rs-406fb048d9 :: cosa.repo.doc_lint.changed_ranges.changed_line_ranges :: RELATED :: run_linter reaches it through --changed
SEARCHED cosa.agents.test_suite.repo_gates.run_doclint :: rs-406fb048d9 :: cosa.repo.branch_analyzer.git_diff_parser.GitDiffParser.get_changed_files :: UNRELATED :: line counting for the branch analyzer
SEARCHED cosa.agents.test_suite.repo_gates.run_doclint :: rs-406fb048d9 :: cosa.repo.doc_lint.changed_ranges.filter_findings :: RELATED :: run_linter reaches it through --changed
SEARCHED cosa.agents.test_suite.repo_gates.run_doclint :: rs-406fb048d9 :: cosa.repo.doc_lint.ts_docs_only_diff.changed_files :: UNRELATED :: the docs-only diff check
SEARCHED cosa.agents.test_suite.repo_gates.run_doclint :: rs-406fb048d9 :: cosa.repo.doc_lint.docs_only_diff.changed_files :: UNRELATED :: the docs-only diff check
SEARCHED cosa.agents.test_suite.repo_gates.run_doclint :: rs-406fb048d9 :: cosa.repo.doc_lint.package_check.check_package :: UNRELATED :: checks one TypeScript package
SEARCHED cosa.agents.test_suite.repo_gates.run_doclint :: rs-406fb048d9 :: lupin_mcp.reuse_merge_gate.resolve_base :: RELATED :: run_gate uses it to name the merge base run_doclint is given
SEARCHED cosa.agents.test_suite.repo_gates.run_doclint :: rs-406fb048d9 :: cosa.repo.doc_lint.scope_gate.report :: RELATED :: Lupin's doclint gate report; another repo has no swept scope
RULING cosa.agents.test_suite.repo_gates.run_doclint :: EXTEND cosa.repo.doc_lint.cli.run_linter :: reuse-receipt: 6fc39ee649de015d
REUSE-OUTCOME 6fc39ee649de015d :: rs-406fb048d9 :: EXTENDED cosa.repo.doc_lint.cli.run_linter :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.repo_gates.run_reuse :: rs-36a658c88c :: lupin_mcp.reuse_merge_gate.main :: SAME_JOB :: the reuse gate; run_reuse calls it with the new --refusals-dir and --since-merge-base
SEARCHED cosa.agents.test_suite.repo_gates.run_reuse :: rs-36a658c88c :: cosa.agents.test_suite.repo_gates.run_gate :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.repo_gates.run_reuse :: rs-36a658c88c :: lupin_mcp.reuse_outcome.log_refusals :: RELATED :: the gate reaches it through main
SEARCHED cosa.agents.test_suite.repo_gates.run_reuse :: rs-36a658c88c :: lupin_mcp.reuse_merge_gate.run :: RELATED :: main calls it; it gains refusals_dir
SEARCHED cosa.agents.test_suite.repo_gates.run_reuse :: rs-36a658c88c :: lupin_mcp.cosa_voice_mcp._reuse_call :: UNRELATED :: the MCP wrapper of the lookup tools
SEARCHED cosa.agents.test_suite.repo_gates.run_reuse :: rs-36a658c88c :: lupin_mcp.reuse_refusals.judge :: RELATED :: the gate reaches it through main
SEARCHED cosa.agents.test_suite.repo_gates.run_reuse :: rs-36a658c88c :: lupin_mcp.reuse_outcome.token_refusals :: RELATED :: the gate reaches it through main
SEARCHED cosa.agents.test_suite.repo_gates.run_reuse :: rs-36a658c88c :: lupin_mcp.reuse_merge_gate.resolve_base :: RELATED :: names the merge base for run_gate
SEARCHED cosa.agents.test_suite.repo_gates.run_reuse :: rs-36a658c88c :: lupin_mcp.reuse_refusals.not_checked :: RELATED :: the gate reaches it through main
SEARCHED cosa.agents.test_suite.repo_gates.run_reuse :: rs-36a658c88c :: lupin_mcp.reuse_refusals.record :: RELATED :: writes refusals.jsonl; it now writes to the run folder
RULING cosa.agents.test_suite.repo_gates.run_reuse :: EXTEND lupin_mcp.reuse_merge_gate.main :: reuse-receipt: 459d565f46fc915a
REUSE-OUTCOME 459d565f46fc915a :: rs-36a658c88c :: EXTENDED lupin_mcp.reuse_merge_gate.main :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.repo_gates.run_repo_command :: rs-ebf498397a :: lupin_mcp.reuse_harness.commands.run_command :: SAME_JOB :: runs a command and never raises; run_repo_command calls it with timeout None
SEARCHED cosa.agents.test_suite.repo_gates.run_repo_command :: rs-ebf498397a :: cosa.agents.shared.worktree_context.run_command_in :: RELATED :: an async runner for the expediters
SEARCHED cosa.agents.test_suite.repo_gates.run_repo_command :: rs-ebf498397a :: cosa.agents.test_suite.repo_gates.run_gate :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.repo_gates.run_repo_command :: rs-ebf498397a :: lupin_mcp.daily_test_promotion.run_command :: RELATED :: a runner that captures output for the daily promotion
SEARCHED cosa.agents.test_suite.repo_gates.run_repo_command :: rs-ebf498397a :: lupin_cli.claude_code.hooks.lib.cron_switch_commit_check._git :: UNRELATED :: runs git
SEARCHED cosa.agents.test_suite.repo_gates.run_repo_command :: rs-ebf498397a :: scripts.dump_solution_cache.run_argv :: RELATED :: raises on a non-zero exit, where a failing command is a gate result
SEARCHED cosa.agents.test_suite.repo_gates.run_repo_command :: rs-ebf498397a :: cosa.agents.test_suite.job.TestSuiteJob._repo_gate_command :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.repo_gates.run_repo_command :: rs-ebf498397a :: scripts.install_db_secrets.run_command :: RELATED :: a runner local to a script
SEARCHED cosa.agents.test_suite.repo_gates.run_repo_command :: rs-ebf498397a :: cosa.utils.main_checkout.run_git :: UNRELATED :: runs git
SEARCHED cosa.agents.test_suite.repo_gates.run_repo_command :: rs-ebf498397a :: cosa.repo.code_health_settings.merge_gate_command :: UNRELATED :: a definition of this same change
RULING cosa.agents.test_suite.repo_gates.run_repo_command :: EXTEND lupin_mcp.reuse_harness.commands.run_command :: reuse-receipt: 53c498c8640ff633
REUSE-OUTCOME 53c498c8640ff633 :: rs-ebf498397a :: EXTENDED lupin_mcp.reuse_harness.commands.run_command :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.repo_gates.run_gate :: rs-a957f38fea :: lupin_mcp.reuse_needset.source_at.ensure_worktree :: SAME_JOB :: makes and locks the detached worktree run_gate measures
SEARCHED cosa.agents.test_suite.repo_gates.run_gate :: rs-a957f38fea :: lupin_mcp.reuse_needset.source_at.unlock :: RELATED :: release calls it after the gate
SEARCHED cosa.agents.test_suite.repo_gates.run_gate :: rs-a957f38fea :: lupin_mcp.reuse_needset.stage_c.in_source_tree :: RELATED :: wraps a call in a source tree for one needset stage
SEARCHED cosa.agents.test_suite.repo_gates.run_gate :: rs-a957f38fea :: cosa.agents.shared.worktree_context.WorktreeContext.__aenter__ :: RELATED :: an async worktree for the expediters, on a branch
SEARCHED cosa.agents.test_suite.repo_gates.run_gate :: rs-a957f38fea :: cosa.repo.code_health_settings.CodeHealthSettingError :: SAME_JOB :: run_gate lets it through, naming the key
SEARCHED cosa.agents.test_suite.repo_gates.run_gate :: rs-a957f38fea :: lupin_mcp.reuse_harness.worktree.Worktrees.create :: RELATED :: cuts and provisions a worktree for a harness run
SEARCHED cosa.agents.test_suite.repo_gates.run_gate :: rs-a957f38fea :: lupin_mcp.reuse_needset.source_at.lock :: RELATED :: ensure_worktree calls it
SEARCHED cosa.agents.test_suite.repo_gates.run_gate :: rs-a957f38fea :: cosa.agents.shared.worktree_context.WorktreeContext :: RELATED :: the expediters' async worktree
SEARCHED cosa.agents.test_suite.repo_gates.run_gate :: rs-a957f38fea :: lupin_mcp.reuse_needset.source_at.full_sha :: SAME_JOB :: run_gate resolves the ref with it
SEARCHED cosa.agents.test_suite.repo_gates.run_gate :: rs-a957f38fea :: cosa.agents.test_suite.repo_gates.remove_copy :: UNRELATED :: an earlier draft, removed for duplicate_check_daily.release
RULING cosa.agents.test_suite.repo_gates.run_gate :: EXTEND lupin_mcp.reuse_needset.source_at.ensure_worktree :: reuse-receipt: 695a526f4270be45
REUSE-OUTCOME 695a526f4270be45 :: rs-a957f38fea :: EXTENDED lupin_mcp.reuse_needset.source_at.ensure_worktree :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.repo_gates.main :: rs-d49ea73a04 :: cosa.agents.test_suite.repo_gates.run_gate :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.repo_gates.main :: rs-d49ea73a04 :: lupin_mcp.reuse_exit_gate.run_gate :: UNRELATED :: the exit gate over crew runs
SEARCHED cosa.agents.test_suite.repo_gates.main :: rs-d49ea73a04 :: lupin_mcp.reuse_merge_gate.main :: RELATED :: the reuse gate's own command line, one of the gates this one runs
SEARCHED cosa.agents.test_suite.repo_gates.main :: rs-d49ea73a04 :: cosa.agents.test_suite.job.TestSuiteJob._repo_gate_command :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.repo_gates.main :: rs-d49ea73a04 :: cosa.repo.doc_lint.range_gate.run_gate :: UNRELATED :: Lupin's commit gate
SEARCHED cosa.agents.test_suite.repo_gates.main :: rs-d49ea73a04 :: code_health.gate.main :: RELATED :: the hook gate of an onboarded repo, the first layer; this is the second
SEARCHED cosa.agents.test_suite.repo_gates.main :: rs-d49ea73a04 :: cosa.repo.doc_lint.scope_gate.main :: UNRELATED :: Lupin's doclint gate
SEARCHED cosa.agents.test_suite.repo_gates.main :: rs-d49ea73a04 :: lupin_mcp.reuse_needset.forced_judge.run_cli :: UNRELATED :: prints a needset stage's JSON
SEARCHED cosa.agents.test_suite.repo_gates.main :: rs-d49ea73a04 :: lupin_mcp.reuse_stage1_run.run_cli :: UNRELATED :: prints a stage 1 run
SEARCHED cosa.agents.test_suite.repo_gates.main :: rs-d49ea73a04 :: cosa.agents.test_suite.repo_gates.RepoGateError :: UNRELATED :: a definition of this same change
RULING cosa.agents.test_suite.repo_gates.main :: DISTINCT the per-repo gate runner's command line :: reuse-receipt: e908f95fd6351fec :: search: rs-d49ea73a04
REUSE-OUTCOME e908f95fd6351fec :: rs-d49ea73a04 :: WROTE_NEW the command line run-repo-gate.sh calls :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.job.repo_suite_refusal :: rs-0448c9c6a7 :: cosa.rest.db.repositories.answer_meaning_repository._refuse_unknown :: RELATED :: raises for a value off a list; the door needs the message as text
SEARCHED cosa.agents.test_suite.job.repo_suite_refusal :: rs-0448c9c6a7 :: cosa.rest.v2.refusal.SubmitRefused :: RELATED :: the v2 door's refusal; the test-suite builder returns a message string, as container_refusal does
SEARCHED cosa.agents.test_suite.job.repo_suite_refusal :: rs-0448c9c6a7 :: cosa.repo.code_health_settings.merge_gates :: RELATED :: gives the list the refusal checks against
SEARCHED cosa.agents.test_suite.job.repo_suite_refusal :: rs-0448c9c6a7 :: cosa.agents.test_suite.job.expand_repo_gates :: UNRELATED :: an earlier draft, removed for _expand_all
SEARCHED cosa.agents.test_suite.job.repo_suite_refusal :: rs-0448c9c6a7 :: cosa.repo.doc_lint.reader_rig_run.RunRefused :: UNRELATED :: a reader rig refusal
SEARCHED cosa.agents.test_suite.job.repo_suite_refusal :: rs-0448c9c6a7 :: cosa.rest.v2.refusal.SubmitRefused.__init__ :: RELATED :: the constructor of SubmitRefused, same reason
SEARCHED cosa.agents.test_suite.job.repo_suite_refusal :: rs-0448c9c6a7 :: cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: UNRELATED :: an earlier draft, removed for repo_merge_gates
SEARCHED cosa.agents.test_suite.job.repo_suite_refusal :: rs-0448c9c6a7 :: cosa.rest.agentic_job_factory._repo_merge_gates :: UNRELATED :: an earlier draft, removed for repo_merge_gates
SEARCHED cosa.agents.test_suite.job.repo_suite_refusal :: rs-0448c9c6a7 :: cosa.repo.code_health_settings.repo_context :: UNRELATED :: names the repo of a checkout
SEARCHED cosa.agents.test_suite.job.repo_suite_refusal :: rs-0448c9c6a7 :: lupin_mcp.podcast_for_rick._refusal :: UNRELATED :: the podcast tool's error dict
RULING cosa.agents.test_suite.job.repo_suite_refusal :: DISTINCT refuses a per-repo job's gate names :: reuse-receipt: 8d7f28382cc04123 :: search: rs-0448c9c6a7
REUSE-OUTCOME 8d7f28382cc04123 :: rs-0448c9c6a7 :: WROTE_NEW the refusal text for a per-repo job :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.job.repo_merge_gates :: rs-a528d3bc76 :: cosa.repo.code_health_settings.repo_context :: RELATED :: refuses an unregistered checkout by path; the job has a name
SEARCHED cosa.agents.test_suite.job.repo_merge_gates :: rs-a528d3bc76 :: cosa.repo.code_health_settings.merge_gates :: SAME_JOB :: reads the list; repo_merge_gates adds the registered-repo check and builds the configuration
SEARCHED cosa.agents.test_suite.job.repo_merge_gates :: rs-a528d3bc76 :: cosa.repo.code_health_settings.repo_settings :: RELATED :: reads the other per-repo settings
SEARCHED cosa.agents.test_suite.job.repo_merge_gates :: rs-a528d3bc76 :: cosa.repo.code_health_settings.CodeHealthSettingError :: SAME_JOB :: passed through, naming the key
SEARCHED cosa.agents.test_suite.job.repo_merge_gates :: rs-a528d3bc76 :: cosa.repo.code_health_settings.read_entries :: RELATED :: merge_gates reads through it
SEARCHED cosa.agents.test_suite.job.repo_merge_gates :: rs-a528d3bc76 :: lupin_mcp.code_health_onboard.check_values :: UNRELATED :: the onboarding check
SEARCHED cosa.agents.test_suite.job.repo_merge_gates :: rs-a528d3bc76 :: cosa.repo.symindex.candidates.storage_paths.build_config :: RELATED :: builds the configuration for the candidate tools, raising CandidateError; the job builds its own as the runner does
SEARCHED cosa.agents.test_suite.job.repo_merge_gates :: rs-a528d3bc76 :: cosa.config.configuration_manager.ConfigurationManager.get :: UNRELATED :: the configuration reader itself
SEARCHED cosa.agents.test_suite.job.repo_merge_gates :: rs-a528d3bc76 :: cosa.config.configuration_manager.ConfigurationManager :: UNRELATED :: the configuration class itself
SEARCHED cosa.agents.test_suite.job.repo_merge_gates :: rs-a528d3bc76 :: cosa.repo.directory_analyzer.exceptions.ConfigurationError.__init__ :: UNRELATED :: the directory analyzer's error
RULING cosa.agents.test_suite.job.repo_merge_gates :: EXTEND cosa.repo.code_health_settings.merge_gates :: reuse-receipt: 24e616a5a52fe884
REUSE-OUTCOME 24e616a5a52fe884 :: rs-a528d3bc76 :: EXTENDED cosa.repo.code_health_settings.merge_gates :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gate_command :: rs-92b0b8dbc0 :: cosa.agents.test_suite.repo_gates.run_gate :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gate_command :: rs-92b0b8dbc0 :: cosa.agents.test_suite.repo_gates.run_repo_command :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gate_command :: rs-92b0b8dbc0 :: cosa.agents.test_suite.job.TestSuiteJob._artifact_path :: SAME_JOB :: names the run folder; _repo_gate_command calls it
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gate_command :: rs-92b0b8dbc0 :: cosa.repo.code_health_settings.merge_gate_command :: UNRELATED :: a definition of this same change
RULING cosa.agents.test_suite.job.TestSuiteJob._repo_gate_command :: DISTINCT builds the argv for one gate of another repo :: reuse-receipt: 6f10cce616d8f52a :: search: rs-92b0b8dbc0
REUSE-OUTCOME 6f10cce616d8f52a :: rs-92b0b8dbc0 :: WROTE_NEW the argv run-repo-gate.sh is called with :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.job.TestSuiteJob._suite_command :: rs-543f78d035 :: cosa.agents.swe_team.test_runner.run_pytest :: UNRELATED :: runs pytest for the swe crew
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._suite_command :: rs-543f78d035 :: cosa.agents.test_suite.job.unknown_suite_names :: RELATED :: checks names against SUITE_SCRIPTS before the job runs
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._suite_command :: rs-543f78d035 :: cosa.agents.test_suite.job.TestSuiteJob._run_suite :: SAME_JOB :: the body came from here; _run_suite now calls it
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._suite_command :: rs-543f78d035 :: cosa.agents.test_suite.job.TestSuiteJob :: UNRELATED :: the job class
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._suite_command :: rs-543f78d035 :: cosa.repo.gate_reachability.read_suite_scripts :: UNRELATED :: reads SUITE_SCRIPTS from source
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._suite_command :: rs-543f78d035 :: lupin_mcp.session_spawner.default_runner :: UNRELATED :: the spawner's subprocess runner
RULING cosa.agents.test_suite.job.TestSuiteJob._suite_command :: DISTINCT the Lupin argv body moved out of _run_suite unchanged :: reuse-receipt: 932ebdef731c4253 :: search: rs-543f78d035
REUSE-OUTCOME 932ebdef731c4253 :: rs-543f78d035 :: WROTE_NEW the existing Lupin suite argv, moved out of _run_suite :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.repo.code_health_settings.merge_gates :: rs-d6fe085d01 :: cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: UNRELATED :: an earlier draft, removed for repo_merge_gates
SEARCHED cosa.repo.code_health_settings.merge_gates :: rs-d6fe085d01 :: cosa.rest.agentic_job_factory._repo_merge_gates :: UNRELATED :: an earlier draft, removed for repo_merge_gates
SEARCHED cosa.repo.code_health_settings.merge_gates :: rs-d6fe085d01 :: cosa.repo.code_health_settings.read_entries :: SAME_JOB :: reads the comma list; merge_gates adds the menu, repeat and command checks
SEARCHED cosa.repo.code_health_settings.merge_gates :: rs-d6fe085d01 :: cosa.repo.code_health_settings.CodeHealthSettingError :: SAME_JOB :: raised naming the key
SEARCHED cosa.repo.code_health_settings.merge_gates :: rs-d6fe085d01 :: cosa.agents.test_suite.job.expand_repo_gates :: UNRELATED :: an earlier draft, removed for _expand_all
SEARCHED cosa.repo.code_health_settings.merge_gates :: rs-d6fe085d01 :: cosa.rest.routers.tasks.get_approval_settings :: UNRELATED :: serves approval settings
SEARCHED cosa.repo.code_health_settings.merge_gates :: rs-d6fe085d01 :: lupin_mcp.code_health_onboard.check_values :: RELATED :: calls merge_gates during onboarding
RULING cosa.repo.code_health_settings.merge_gates :: EXTEND cosa.repo.code_health_settings.read_entries :: reuse-receipt: 73e06dbf50f3a48d
REUSE-OUTCOME 73e06dbf50f3a48d :: rs-d6fe085d01 :: EXTENDED cosa.repo.code_health_settings.read_entries :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.repo.code_health_settings.merge_gate_command :: rs-a73538fbd4 :: cosa.repo.code_health_settings.read_text :: SAME_JOB :: reads one key as stripped text; merge_gate_command names the key
SEARCHED cosa.repo.code_health_settings.merge_gate_command :: rs-a73538fbd4 :: cosa.rest.agentic_job_factory._repo_merge_gates :: UNRELATED :: an earlier draft, removed for repo_merge_gates
SEARCHED cosa.repo.code_health_settings.merge_gate_command :: rs-a73538fbd4 :: cosa.repo.code_health_settings.read_required_text :: RELATED :: refuses a blank value; a blank command is allowed unless repo-command is listed
SEARCHED cosa.repo.code_health_settings.merge_gate_command :: rs-a73538fbd4 :: lupin_mcp.code_health_onboard.check_values :: RELATED :: reads every per-repo setting during onboarding
SEARCHED cosa.repo.code_health_settings.merge_gate_command :: rs-a73538fbd4 :: cosa.repo.branch_analyzer.config_loader.ConfigLoader.get :: UNRELATED :: the branch analyzer's YAML config
SEARCHED cosa.repo.code_health_settings.merge_gate_command :: rs-a73538fbd4 :: cosa.repo.code_health_settings.read_entries :: RELATED :: the list reader
SEARCHED cosa.repo.code_health_settings.merge_gate_command :: rs-a73538fbd4 :: cosa.repo.code_health_settings.merge_gates :: UNRELATED :: a definition of this same change
SEARCHED cosa.repo.code_health_settings.merge_gate_command :: rs-a73538fbd4 :: cosa.agents.io_models.field_validators.require_nonempty :: UNRELATED :: a model field validator
SEARCHED cosa.repo.code_health_settings.merge_gate_command :: rs-a73538fbd4 :: cosa.repo.symindex.candidates.storage_paths._read :: UNRELATED :: reads a storage key
SEARCHED cosa.repo.code_health_settings.merge_gate_command :: rs-a73538fbd4 :: cosa.repo.code_health_settings.repo_settings :: RELATED :: reads the other per-repo settings
RULING cosa.repo.code_health_settings.merge_gate_command :: EXTEND cosa.repo.code_health_settings.read_text :: reuse-receipt: de2505c601c19946
REUSE-OUTCOME de2505c601c19946 :: rs-a73538fbd4 :: EXTENDED cosa.repo.code_health_settings.read_text :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.repo_gates.remove_copy :: rs-d6af924dc5 :: lupin_mcp.reuse_harness.worktree.Worktrees.remove :: RELATED :: deletes a harness worktree, not a locked detached copy
SEARCHED cosa.agents.test_suite.repo_gates.remove_copy :: rs-d6af924dc5 :: lupin_mcp.duplicate_check_daily.release :: SAME_JOB :: unlocks and removes a detached worktree without raising: the same body; run_gate calls it and remove_copy is gone
SEARCHED cosa.agents.test_suite.repo_gates.remove_copy :: rs-d6af924dc5 :: cosa.utils.main_checkout.run_git :: UNRELATED :: runs git
SEARCHED cosa.agents.test_suite.repo_gates.remove_copy :: rs-d6af924dc5 :: lupin_mcp.reuse_merge_gate._git :: UNRELATED :: runs git
SEARCHED cosa.agents.test_suite.repo_gates.remove_copy :: rs-d6af924dc5 :: lupin_mcp.reuse_needset.source_at.unlock :: RELATED :: release calls it
SEARCHED cosa.agents.test_suite.repo_gates.remove_copy :: rs-d6af924dc5 :: cosa.agents.test_suite.repo_gates.run_gate :: UNRELATED :: a definition of this same change
SEARCHED cosa.agents.test_suite.repo_gates.remove_copy :: rs-d6af924dc5 :: cosa.agents.shared.worktree_context.WorktreeContext :: RELATED :: the expediters' async worktree
SEARCHED cosa.agents.test_suite.repo_gates.remove_copy :: rs-d6af924dc5 :: cosa.rest.code_identity._run_git :: UNRELATED :: runs git
SEARCHED cosa.agents.test_suite.repo_gates.remove_copy :: rs-d6af924dc5 :: lupin_mcp.reuse_harness.worktree.Worktrees :: RELATED :: a harness's worktrees
SEARCHED cosa.agents.test_suite.repo_gates.remove_copy :: rs-d6af924dc5 :: scripts.stale-seat-scan._git :: UNRELATED :: runs git
RULING cosa.agents.test_suite.repo_gates.remove_copy :: DUPLICATE :: reuse-receipt: fcf31b8549075eec
REUSE-OUTCOME fcf31b8549075eec :: rs-d6af924dc5 :: REUSED lupin_mcp.duplicate_check_daily.release :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.repo_gates.reuse_data_dir :: rs-67a4b58eba :: cosa.repo.code_health_settings.repo_context :: RELATED :: gives reuse_review_dir but needs the whole configuration
SEARCHED cosa.agents.test_suite.repo_gates.reuse_data_dir :: rs-67a4b58eba :: cosa.repo.symindex.candidates.storage_paths.data_subdir :: RELATED :: the folder name; data_dir joins it to the fleet root
SEARCHED cosa.agents.test_suite.repo_gates.reuse_data_dir :: rs-67a4b58eba :: cosa.repo.symindex.paths.data_dir :: SAME_JOB :: fleet data root of the repo joined to data_subdir: the same body; run_reuse calls it and reuse_data_dir is gone
SEARCHED cosa.agents.test_suite.repo_gates.reuse_data_dir :: rs-67a4b58eba :: cosa.rest.job_service.target_folders :: RELATED :: names a job's checkout and data folder for the REST jobs
SEARCHED cosa.agents.test_suite.repo_gates.reuse_data_dir :: rs-67a4b58eba :: cosa.repo.symindex.librarian_tick.data_dir :: UNRELATED :: the librarian's folder
SEARCHED cosa.agents.test_suite.repo_gates.reuse_data_dir :: rs-67a4b58eba :: lupin_mcp.reuse_tools.ReuseContext :: RELATED :: the lookup tools' environment
SEARCHED cosa.agents.test_suite.repo_gates.reuse_data_dir :: rs-67a4b58eba :: cosa.repo.symindex.candidates.shadow_audit._folder :: UNRELATED :: a shadow audit subfolder
SEARCHED cosa.agents.test_suite.repo_gates.reuse_data_dir :: rs-67a4b58eba :: lupin_mcp.reuse_tools.ReuseContext.__init__ :: RELATED :: the lookup tools' environment
SEARCHED cosa.agents.test_suite.repo_gates.reuse_data_dir :: rs-67a4b58eba :: lupin_mcp.reuse_refusals.default_data_dir :: RELATED :: the data folder of the working directory, not of a named checkout
SEARCHED cosa.agents.test_suite.repo_gates.reuse_data_dir :: rs-67a4b58eba :: cosa.rest.routers.reuse_candidates.data_root :: UNRELATED :: the vectors folder root
RULING cosa.agents.test_suite.repo_gates.reuse_data_dir :: DUPLICATE :: reuse-receipt: f91e4040a46ff629
REUSE-OUTCOME f91e4040a46ff629 :: rs-67a4b58eba :: REUSED cosa.repo.symindex.paths.data_dir :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.job.expand_repo_gates :: rs-82a9dc4dbc :: cosa.agents.test_suite.job._expand_all :: SAME_JOB :: expands all in place and drops repeats; it gains a components argument and expand_repo_gates is gone
SEARCHED cosa.agents.test_suite.job.expand_repo_gates :: rs-82a9dc4dbc :: lupin_cli.claude_code.hooks.lib.dm_inbox_reconcile._dedup_tail :: UNRELATED :: trims a DM inbox
SEARCHED cosa.agents.test_suite.job.expand_repo_gates :: rs-82a9dc4dbc :: cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: UNRELATED :: an earlier draft, removed for repo_merge_gates
SEARCHED cosa.agents.test_suite.job.expand_repo_gates :: rs-82a9dc4dbc :: lupin_cli.claude_code.hooks.lib.heartbeat_user_gates.upsert_gate :: UNRELATED :: a heartbeat gate row
RULING cosa.agents.test_suite.job.expand_repo_gates :: DUPLICATE :: reuse-receipt: c3c7e0eb0aba63ee
REUSE-OUTCOME c3c7e0eb0aba63ee :: rs-82a9dc4dbc :: REUSED cosa.agents.test_suite.job._expand_all :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: rs-4013c45c98 :: cosa.repo.code_health_settings.read_entries :: RELATED :: merge_gates reads through it
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: rs-4013c45c98 :: cosa.rest.agentic_job_factory._repo_merge_gates :: SAME_JOB :: the door's twin of this method; both are now repo_merge_gates
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: rs-4013c45c98 :: cosa.repo.code_health_settings.merge_gates :: SAME_JOB :: the reader both call
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: rs-4013c45c98 :: cosa.config.configuration_manager.ConfigurationManager.get :: UNRELATED :: the configuration reader itself
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: rs-4013c45c98 :: cosa.repo.code_health_settings.repo_settings :: RELATED :: reads the other per-repo settings
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: rs-4013c45c98 :: cosa.repo.code_health_settings.repo_context :: RELATED :: names the repo of a checkout
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: rs-4013c45c98 :: lupin_mcp.code_health_onboard.check_values :: UNRELATED :: the onboarding check
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: rs-4013c45c98 :: cosa.repo.symindex.librarian_tick.read_value :: UNRELATED :: the librarian's reader
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: rs-4013c45c98 :: cosa.repo.code_health_settings.CodeHealthSettingError :: SAME_JOB :: passed through, naming the key
SEARCHED cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: rs-4013c45c98 :: cosa.repo.code_health_settings.repo_key :: RELATED :: builds the key merge_gates reads
RULING cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: DUPLICATE :: reuse-receipt: b4e2ebe3690356d1
REUSE-OUTCOME b4e2ebe3690356d1 :: rs-4013c45c98 :: REUSED cosa.agents.test_suite.job.repo_merge_gates :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.rest.agentic_job_factory._repo_merge_gates :: rs-7c0e691239 :: cosa.repo.code_health_settings.merge_gates :: SAME_JOB :: the reader both call
SEARCHED cosa.rest.agentic_job_factory._repo_merge_gates :: rs-7c0e691239 :: cosa.agents.test_suite.job.TestSuiteJob._repo_gates :: SAME_JOB :: the job's twin of this function; both are now repo_merge_gates
SEARCHED cosa.rest.agentic_job_factory._repo_merge_gates :: rs-7c0e691239 :: cosa.repo.code_health_settings.repo_context :: RELATED :: names the repo of a checkout
SEARCHED cosa.rest.agentic_job_factory._repo_merge_gates :: rs-7c0e691239 :: cosa.repo.code_health_settings.CodeHealthSettingError :: SAME_JOB :: passed through, naming the key
SEARCHED cosa.rest.agentic_job_factory._repo_merge_gates :: rs-7c0e691239 :: cosa.repo.code_health_settings.repo_settings :: RELATED :: reads the other per-repo settings
SEARCHED cosa.rest.agentic_job_factory._repo_merge_gates :: rs-7c0e691239 :: lupin_mcp.code_health_onboard.check_values :: UNRELATED :: the onboarding check
SEARCHED cosa.rest.agentic_job_factory._repo_merge_gates :: rs-7c0e691239 :: cosa.repo.code_health_settings.read_entries :: RELATED :: merge_gates reads through it
SEARCHED cosa.rest.agentic_job_factory._repo_merge_gates :: rs-7c0e691239 :: cosa.repo.code_health_settings.read_required_text :: UNRELATED :: reads a key with no default
RULING cosa.rest.agentic_job_factory._repo_merge_gates :: DUPLICATE :: reuse-receipt: 642d92adf7859f30
REUSE-OUTCOME 642d92adf7859f30 :: rs-7c0e691239 :: REUSED cosa.agents.test_suite.job.repo_merge_gates :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

## Reuse review: the reuse tools move to their own server (plan section 6.3, step 4, row 9cc79332)

Every definition below moved from `src/lupin_mcp/cosa_voice_mcp.py` with its code unchanged; only its address is new.

SEARCHED lupin_mcp.reuse_mcp_server._reuse_call :: rs-dd02691b46 :: cosa.agents.prediction_engine.prediction_engine.PredictionEngine.record_three_way_shadow :: UNRELATED :: records a shadow forecast
SEARCHED lupin_mcp.reuse_mcp_server._reuse_call :: rs-dd02691b46 :: cosa.utils.tree_state.tree_state_line :: UNRELATED :: builds the tree-state stamp line
SEARCHED lupin_mcp.reuse_mcp_server._reuse_call :: rs-dd02691b46 :: cosa.agents.prediction_engine.prediction_engine.PredictionEngine.record_forecast :: UNRELATED :: writes a forecast row
SEARCHED lupin_mcp.reuse_mcp_server._reuse_call :: rs-dd02691b46 :: cosa.agents.test_suite.job.TestSuiteJob._run_suite :: UNRELATED :: runs one test-suite tier
SEARCHED lupin_mcp.reuse_mcp_server._reuse_call :: rs-dd02691b46 :: cosa.rest.routers.tasks.create_task :: UNRELATED :: creates a task-store row
SEARCHED lupin_mcp.reuse_mcp_server._reuse_call :: rs-dd02691b46 :: lupin_mcp.reuse_seeded_miss_e2e.make_context :: UNRELATED :: assemble the reuse-lookup context wired to the substitute stage and a chosen transport
SEARCHED lupin_mcp.reuse_mcp_server._reuse_call :: rs-dd02691b46 :: lupin_mcp.reuse_mcp_server._reuse_unavailable :: RELATED :: moved in the same change; each tool forwards through _reuse_call
SEARCHED lupin_mcp.reuse_mcp_server._reuse_call :: rs-dd02691b46 :: lupin_mcp.reuse_tools.context_from_environment :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server._reuse_call :: rs-dd02691b46 :: lupin_mcp.reuse_tools.store_receipt :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server._reuse_call :: rs-dd02691b46 :: lupin_mcp.reuse_tools.ReuseContext :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server._reuse_call :: rs-dd02691b46 :: lupin_mcp.reuse_tools.ReuseContext.__init__ :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
RULING lupin_mcp.reuse_mcp_server._reuse_call :: DISTINCT moved unchanged from cosa_voice_mcp :: reuse-receipt: f2872d75eaf9a75a :: search: rs-dd02691b46
REUSE-OUTCOME f2872d75eaf9a75a :: rs-dd02691b46 :: WROTE_NEW the same helper moved from cosa_voice_mcp to the reuse server module, code unchanged :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step4

SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.agents.llm_client_factory.LlmClientFactory.AgentWrapper.run :: RELATED :: a sync method that drives one async agent call; not a tool decorator
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.agents.utils.voice_io.quick_smoke_test :: UNRELATED :: a module smoke test
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.agents.podcast_generator.voice_io.quick_smoke_test :: UNRELATED :: a module smoke test
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.rest.routers.jobs.quick_smoke_test :: UNRELATED :: a module smoke test
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.agents.deep_research.voice_io.quick_smoke_test :: UNRELATED :: a module smoke test
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.rest.routers.notifications._persist_notification_sync :: RELATED :: one call run off the event loop; a single helper, not a decorator that registers tools
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.rest.routers.notifications._update_notification_state_sync :: RELATED :: one call run off the event loop; a single helper, not a decorator that registers tools
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.rest.running_fifo_queue.RunningFifoQueue._execute_agentic_in_pool :: RELATED :: one call run off the event loop; a single helper, not a decorator that registers tools
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.repo.doc_lint.model_transport.complete_sync :: RELATED :: one call run off the event loop; a single helper, not a decorator that registers tools
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: lupin_app.main._run_managed_bounce_all_clear :: RELATED :: one call run off the event loop; a single helper, not a decorator that registers tools
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.rest.routers.notifications._mark_answer_delivered_sync :: RELATED :: one call run off the event loop; a single helper, not a decorator that registers tools
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.rest.routers.notifications._submit_response_sync :: RELATED :: one call run off the event loop; a single helper, not a decorator that registers tools
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.agents.podcast_generator.drive_hook._publish_sync :: RELATED :: one blocking upload run on a worker thread; a single helper, not a decorator
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.rest.routers.notifications._record_review_ruling_sync :: RELATED :: one call run off the event loop; a single helper, not a decorator that registers tools
SEARCHED lupin_mcp.offloaded_tool.offloaded_tool :: rs-9ad57ddd85 :: cosa.agents.principle_learner.extractor_job.PrincipleExtractorJob._complete_sync :: RELATED :: one call run off the event loop; a single helper, not a decorator that registers tools
RULING lupin_mcp.offloaded_tool.offloaded_tool :: DISTINCT moved unchanged from cosa_voice_mcp :: reuse-receipt: 8727976489815a8c :: search: rs-9ad57ddd85
REUSE-OUTCOME 8727976489815a8c :: rs-9ad57ddd85 :: WROTE_NEW the same decorator moved out of cosa_voice_mcp so the reuse server need not import the voice server :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step4

SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: cosa.agents.test_suite.job.TestSuiteJob._run_suite :: UNRELATED :: runs one test-suite tier
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: cosa.repo.doc_lint.model_transport._agy_call :: UNRELATED :: one model call through a transport
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: lupin_mcp.reap_branch.probe_seat_branches :: UNRELATED :: probes seat branches before a reap
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: lupin_mcp.reuse_harness.server.Servers.start :: UNRELATED :: starts the harness server
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: cosa.agents.notification_proxy.verification.LlmAnswerVerifier.verify :: UNRELATED :: checks an answer with a model
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: lupin_mcp.reuse_tools.ReuseError :: UNRELATED :: represent an expected failure that is handed back to the caller as a structured error rather than a verdict
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: lupin_mcp.approved_job_tools._refusal :: UNRELATED :: build a uniform error reply describing why a request was refused
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: lupin_mcp.reuse_mcp_server._reuse_call :: RELATED :: moved in the same change; each tool forwards through _reuse_call
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: cosa.utils.model_server_liveness.ModelServerUnavailable :: UNRELATED :: signal that a backend a run needs is not answering, so a long run can be refused upfront
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: cosa.repo.symindex.errors.DependencyMissing.__init__ :: UNRELATED :: builds the error for a missing external tool
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: lupin_mcp.reuse_tools.ReuseError.__init__ :: UNRELATED :: record a failure's short name and optional detail when raising a structured error
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: cosa.rest.routers.reuse_candidates.failure :: UNRELATED :: turn a candidate-search error into a response carrying the right status and explanation
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: lupin_mcp.reuse_harness.errors.HarnessError.__init__ :: UNRELATED :: build a failure from a code and optional detail, ensuring the message begins with that code
SEARCHED lupin_mcp.reuse_mcp_server._reuse_unavailable :: rs-dfa3f82c2a :: lupin_mcp.reuse_needset.errors.NeedsetError.__init__ :: UNRELATED :: build a failure from a code and optional detail, ensuring the message begins with that code
RULING lupin_mcp.reuse_mcp_server._reuse_unavailable :: DISTINCT moved unchanged from cosa_voice_mcp :: reuse-receipt: 0cdc08c88cd81470 :: search: rs-dfa3f82c2a
REUSE-OUTCOME 0cdc08c88cd81470 :: rs-dfa3f82c2a :: WROTE_NEW the same error dict helper moved from cosa_voice_mcp, code unchanged :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step4

SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: lupin_mcp.reuse_tools._run_question :: RELATED :: the implementation the tool forwards to through _reuse_call
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: lupin_mcp.session_spawner.spawn_sessions :: UNRELATED :: spawns worker seats
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: cosa.utils.tree_state.tree_state_line :: UNRELATED :: builds the tree-state stamp line
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: lupin_mcp.reuse_mcp_server.fetch_similar :: RELATED :: a sibling tool moved in the same change
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: cosa.repo.symindex.verdict.decide :: UNRELATED :: applies the verdict policy
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: lupin_mcp.reuse_tools.check_exists_impl :: RELATED :: the implementation this tool forwards to; the tool adds no logic
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: lupin_mcp.reuse_tools.sweep_need_impl :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: lupin_mcp.reuse_tools._need_impl :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: lupin_mcp.reuse_tools.run_question :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: lupin_mcp.reuse_mcp_server._reuse_call :: RELATED :: moved in the same change; each tool forwards through _reuse_call
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: lupin_mcp.reuse_tools._route :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: lupin_mcp.reuse_tools.unstored_need_impl :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: cosa.rest.routers.reuse_candidates.search :: UNRELATED :: rank a stated need against a held set of entries and return the best matches
SEARCHED lupin_mcp.reuse_mcp_server.check_exists :: rs-b48ad7793f :: lupin_mcp.reuse_e2e_run.ask_old :: UNRELATED :: ask whether an existing need already has a match, using the original phrasing of the reuse question
RULING lupin_mcp.reuse_mcp_server.check_exists :: DISTINCT the tool moved unchanged from cosa_voice_mcp :: reuse-receipt: efb0753935fad070 :: search: rs-b48ad7793f
REUSE-OUTCOME efb0753935fad070 :: rs-b48ad7793f :: WROTE_NEW the check_exists tool moved from cosa_voice_mcp to the reuse server, which the voice server still registers :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step4

SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: cosa.repo.duplicate_check.proof.label_prep.monolith_every_definition :: UNRELATED :: lists definitions for labelling
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_refusals.main :: UNRELATED :: reports reuse refusals
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: cosa.repo.duplicate_check.proof.label_prep.monolith_definitions :: UNRELATED :: lists definitions above a size
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: cosa.repo.duplicate_check.proof.proof_cli.stage_pool :: UNRELATED :: stages a definition pool
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_mcp_server.record_search :: RELATED :: a sibling tool moved in the same change
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_tools.fetch_similar_impl :: RELATED :: the implementation this tool forwards to; the tool adds no logic
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_tools._fetch_similar :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_tools._run_question :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_tools.check_exists_impl :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_tools.language_error :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_mcp_server._reuse_call :: RELATED :: moved in the same change; each tool forwards through _reuse_call
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_tools._shortlist_ids :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_needset.keys.work_alike_candidates :: UNRELATED :: lists symbols that may serve the same purpose, for the needset runs
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_tools._same_body :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.fetch_similar :: rs-029571c136 :: lupin_mcp.reuse_needset.keys.vector_candidates :: UNRELATED :: ranks nearby symbols by stored embedding, for the needset runs
RULING lupin_mcp.reuse_mcp_server.fetch_similar :: DISTINCT the tool moved unchanged from cosa_voice_mcp :: reuse-receipt: a1285f8eec2763ad :: search: rs-029571c136
REUSE-OUTCOME a1285f8eec2763ad :: rs-029571c136 :: WROTE_NEW the fetch_similar tool moved from cosa_voice_mcp to the reuse server, which the voice server still registers :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step4

SEARCHED lupin_mcp.reuse_mcp_server.read_capability :: rs-14de2ebe8d :: lupin_mcp.reuse_mcp_server.fetch_similar :: RELATED :: a sibling tool moved in the same change
SEARCHED lupin_mcp.reuse_mcp_server.read_capability :: rs-14de2ebe8d :: cosa.rest.routers.notifications.notify_user :: UNRELATED :: sends a notification
SEARCHED lupin_mcp.reuse_mcp_server.read_capability :: rs-14de2ebe8d :: lupin_mcp.session_spawner.spawn_sessions :: UNRELATED :: spawns worker seats
SEARCHED lupin_mcp.reuse_mcp_server.read_capability :: rs-14de2ebe8d :: cosa.agents.deep_research.cli.run_research :: UNRELATED :: runs a research job
SEARCHED lupin_mcp.reuse_mcp_server.read_capability :: rs-14de2ebe8d :: cosa.rest.db.repositories.notification_repository.NotificationRepository.create_notification :: UNRELATED :: inserts a notification row
SEARCHED lupin_mcp.reuse_mcp_server.read_capability :: rs-14de2ebe8d :: lupin_mcp.reuse_tools.read_capability_impl :: RELATED :: the implementation this tool forwards to; the tool adds no logic
SEARCHED lupin_mcp.reuse_mcp_server.read_capability :: rs-14de2ebe8d :: lupin_mcp.reuse_stage1_run.load_inputs :: UNRELATED :: read the code index the same way the live tool does, refusing when it is not ready
SEARCHED lupin_mcp.reuse_mcp_server.read_capability :: rs-14de2ebe8d :: lupin_mcp.reuse_mcp_server._reuse_call :: RELATED :: moved in the same change; each tool forwards through _reuse_call
RULING lupin_mcp.reuse_mcp_server.read_capability :: DISTINCT the tool moved unchanged from cosa_voice_mcp :: reuse-receipt: 31cc19c5793c3995 :: search: rs-14de2ebe8d
REUSE-OUTCOME 31cc19c5793c3995 :: rs-14de2ebe8d :: WROTE_NEW the read_capability tool moved from cosa_voice_mcp to the reuse server, which the voice server still registers :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step4

SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: lupin_mcp.session_spawner.spawn_sessions :: UNRELATED :: spawns worker seats
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: cosa.agents.utils.sender_id._worktree_owner_basename :: UNRELATED :: names a worktree's repo
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: lupin_mcp.reuse_tools.context_from_environment :: RELATED :: builds the context _reuse_call passes on
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: cosa.rest.routers.notifications.notify_user :: UNRELATED :: sends a notification
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: cosa.repo.symindex.paths.data_dir :: UNRELATED :: the per-repo data directory
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: lupin_mcp.reuse_search.record_search_impl :: RELATED :: the implementation this tool forwards to; the tool adds no logic
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: lupin_mcp.reuse_search._search :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: lupin_mcp.reuse_mcp_server.fetch_similar :: RELATED :: moved in the same change; each tool forwards through _reuse_call
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: cosa.repo.duplicate_check.candidates.embedding_list :: UNRELATED :: rank the definitions whose body embeddings are most similar to a given one, returning the closest few
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: lupin_mcp.reuse_mcp_server._reuse_call :: RELATED :: moved in the same change; each tool forwards through _reuse_call
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: lupin_mcp.reuse_mcp_server.check_exists :: RELATED :: moved in the same change; each tool forwards through _reuse_call
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: lupin_mcp.reuse_search.run_search :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: lupin_cli.claude_code.hooks.lib.kill_guard._tree_root_of :: UNRELATED :: locate the version-control root above a directory and tell whether that checkout is an isolated linked one
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: cosa.repo.symindex.candidates.search.answer_for_stage :: UNRELATED :: merges keyword, vector and wiki rankings into one shortlist
SEARCHED lupin_mcp.reuse_mcp_server.record_search :: rs-a21a6fded7 :: cosa.repo.symindex.candidates.search.main :: UNRELATED :: serves one candidate lookup as a standalone process
RULING lupin_mcp.reuse_mcp_server.record_search :: DISTINCT the tool moved unchanged from cosa_voice_mcp :: reuse-receipt: f7fe47a240e005aa :: search: rs-a21a6fded7
REUSE-OUTCOME f7fe47a240e005aa :: rs-a21a6fded7 :: WROTE_NEW the record_search tool moved from cosa_voice_mcp to the reuse server, which the voice server still registers :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step4

SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: cosa.rest.routers.notifications.notify_user :: UNRELATED :: sends a notification
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: lupin_mcp.session_spawner.spawn_sessions :: UNRELATED :: spawns worker seats
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: cosa.repo.run_git_loc_delta_global._analyze_repos :: UNRELATED :: counts lines across repos
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: lupin_mcp.reuse_mcp_server.record_search :: RELATED :: a sibling tool moved in the same change
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: cosa.rest.routers.tasks.query_tasks :: UNRELATED :: the REST endpoint that queries the task store
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: lupin_mcp.reuse_tools.replay_impl :: RELATED :: the implementation this tool forwards to; the tool adds no logic
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: lupin_mcp.reuse_mcp_server._reuse_call :: RELATED :: moved in the same change; each tool forwards through _reuse_call
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: lupin_cli.claude_code.hooks.lib.kill_guard._tree_root_of :: UNRELATED :: locate the version-control root above a directory and tell whether that checkout is an isolated linked one
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: lupin_mcp.reuse_needset.revalidate.main :: UNRELATED :: re-runs a stored needset check from the command line
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: lupin_mcp.reuse_tools.load_receipt :: RELATED :: reuse lookup code the tool reaches through _reuse_call; the move does not touch it
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: cosa.research.phi4_flash_lite_study.replay_harness.load_frozen_rows :: UNRELATED :: loads a pinned, checksum-verified test set for a study
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: lupin_mcp.reuse_needset.freeze.require_same :: UNRELATED :: refuses a needset run whose index or vectors changed
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: cosa.memory.solution_snapshot.SolutionSnapshot.run_code :: UNRELATED :: re-runs a saved solution's code
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: lupin_mcp.reuse_needset.finalize._frozen_hashes :: UNRELATED :: checks a record carries its three snapshot fingerprints
SEARCHED lupin_mcp.reuse_mcp_server.replay :: rs-08bd8a64ce :: lupin_mcp.reuse_harness.freeze.build_spec :: UNRELATED :: assemble the frozen, validated description of one run from a named commit so repeated runs match exactly
RULING lupin_mcp.reuse_mcp_server.replay :: DISTINCT the tool moved unchanged from cosa_voice_mcp :: reuse-receipt: 59da7a8d63f00989 :: search: rs-08bd8a64ce
REUSE-OUTCOME 59da7a8d63f00989 :: rs-08bd8a64ce :: WROTE_NEW the replay tool moved from cosa_voice_mcp to the reuse server, which the voice server still registers :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step4

## Reuse review: the reuse server names its own settings block (plan section 6.3, step 4, row 0fb082f4)

The plugin manifest no longer builds the settings argument, because the `${VAR:-default}` form is documented only for `.mcp.json`. The server reads `LUPIN_MCP_CONFIG_BLOCK` itself and falls back to the development block. Each candidate of the lookup and the search is listed below with a ruling.

SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: lupin_mcp.fleet_cap_ini_io.active_block :: RELATED :: the inverse: it reads the block back out of LUPIN_CONFIG_MGR_CLI_ARGS, and its default is written with a space, not the plus the argument needs
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: lupin_arbiter_app.health_watcher._parse_env_value :: UNRELATED :: reads one key from a docker container's environment list
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: cosa.config.configuration_manager.ConfigurationManager.__init__ :: RELATED :: the reader of the argument this function writes
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: lupin_mcp.duplicate_check_daily.settings_of :: UNRELATED :: picks an injected configuration or loads the process one
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: lupin_mcp.reuse_needset.launch_preflight.parse_args :: UNRELATED :: parses one command line with environment defaults
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: cosa.repo.duplicate_check.config.is_empty :: UNRELATED :: says whether a decision field is unset
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: cosa.config.configuration_manager.ConfigurationManager.init :: RELATED :: reloads settings once the argument names a block
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: cosa.config.configuration_manager.ConfigurationManager :: RELATED :: the settings class that reads the argument
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: lupin_mcp.daily_test_promotion.config_manager :: UNRELATED :: returns the configuration one job reads
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: cosa.training.peft_trainer.PeftTrainer.set_lupin_env_vars :: RELATED :: writes the same argument fixed at the development block, inside a trainer method that also sets other variables
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: cosa.rest.routers.system.init :: UNRELATED :: the endpoint that swaps the server's block at run time
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: cosa.rest.db.database.get_database_url :: UNRELATED :: builds the database address
SEARCHED lupin_mcp.reuse_mcp_server.apply_config_block :: rs-8a4dbd8017 :: scripts.lupin_config.cmd_init :: UNRELATED :: writes the user's local config file
RULING lupin_mcp.reuse_mcp_server.apply_config_block :: DISTINCT nothing in Python builds the argument from a named block with a default; install-cosa-voice.sh does it in shell :: reuse-receipt: 2d549db0964aa93b :: search: rs-8a4dbd8017
REUSE-OUTCOME 2d549db0964aa93b :: rs-8a4dbd8017 :: WROTE_NEW builds the settings argument from LUPIN_MCP_CONFIG_BLOCK, defaulting to the development block, as install-cosa-voice.sh does :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step4

## Reuse review: the markdown scope file in the per-repo doclint gate and the pre-commit hook (plan section 6.3, step 3, row e7ae1d8e)

An onboarded repo can name a page-class file in `external repo <name> markdown scope file`. The :8000 doclint step reads it at the merge base and the code-health pre-commit hook reads it at HEAD. Both hold each Markdown finding to its page's class. Two lookups changed the code: read_scope now reads through page_pairs.read_at, and markdown_scope_file shares one helper with wiki_dir, whose body it repeated.

SEARCHED cosa.repo.doc_lint.markdown_scope.parse_scope :: rs-919d49b719 :: cosa.utils.util.get_file_as_list :: UNRELATED :: reads a file into lines with optional filters; no classes, no refusal of a bad line
SEARCHED cosa.repo.doc_lint.markdown_scope.parse_scope :: rs-919d49b719 :: cosa.repo.doc_lint.split_check.non_blank_lines :: UNRELATED :: numbers the non-blank lines of a page for a comparison
SEARCHED cosa.repo.doc_lint.markdown_scope.parse_scope :: rs-919d49b719 :: cosa.repo.doc_lint.markdown_scope.read_scope :: RELATED :: its caller, which supplies the text
SEARCHED cosa.repo.doc_lint.markdown_scope.parse_scope :: rs-919d49b719 :: code_health.gate.markdown_keep :: RELATED :: the glue that calls the module for both gates
SEARCHED cosa.repo.doc_lint.markdown_scope.parse_scope :: rs-919d49b719 :: cosa.repo.code_health_settings.markdown_scope_file :: RELATED :: the setting that names the scope file
RULING cosa.repo.doc_lint.markdown_scope.parse_scope :: DISTINCT nothing in Lupin parses a class-and-path file; the mobile app's own parser lives in that repo :: reuse-receipt: 29b960e714848135 :: search: rs-919d49b719
REUSE-OUTCOME 29b960e714848135 :: rs-919d49b719 :: WROTE_NEW parses the class-and-path lines the mobile app's markdown gate reads, refusing an unknown class, a bad path or a repeat :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.repo.doc_lint.markdown_scope.class_of :: rs-0c00810622 :: cosa.repo.doc_lint.pool_builder.prefix_of :: UNRELATED :: normalises one folder name to end in a slash
SEARCHED cosa.repo.doc_lint.markdown_scope.class_of :: rs-0c00810622 :: lupin_mcp.reuse_tools.in_scope :: UNRELATED :: matches a file against a capability page's dotted module scope
SEARCHED cosa.repo.doc_lint.markdown_scope.class_of :: rs-0c00810622 :: cosa.repo.doc_lint.gate.in_blocking_package :: RELATED :: a prefix test over folders, but any match wins, where class_of needs the longest and file entries too
SEARCHED cosa.repo.doc_lint.markdown_scope.class_of :: rs-0c00810622 :: code_health.gate.markdown_keep :: RELATED :: the glue that calls the module for both gates
SEARCHED cosa.repo.doc_lint.markdown_scope.class_of :: rs-0c00810622 :: cosa.repo.doc_lint.markdown_scope.parse_scope :: RELATED :: a sibling in the scope module: parses the file's lines
SEARCHED cosa.repo.doc_lint.markdown_scope.class_of :: rs-0c00810622 :: cosa.repo.doc_lint.markdown_scope.read_scope :: RELATED :: a sibling in the scope module: reads the file at a revision
RULING cosa.repo.doc_lint.markdown_scope.class_of :: DISTINCT longest match over folder and file entries with a default; in_blocking_package answers only yes or no :: reuse-receipt: d37b9cd791f7d35c :: search: rs-0c00810622
REUSE-OUTCOME d37b9cd791f7d35c :: rs-0c00810622 :: WROTE_NEW the longest-matching-entry class of one page, reference when nothing matches :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.repo.doc_lint.markdown_scope.read_scope :: rs-43e47e4578 :: cosa.repo.doc_lint.page_pairs.read_at :: RELATED :: reads a file at a revision and answers None when it is absent; read_scope now calls it
SEARCHED cosa.repo.doc_lint.markdown_scope.read_scope :: rs-43e47e4578 :: cosa.repo.doc_lint.reader_rig_run.read_at :: RELATED :: the same read, but it raises RunRefused for an absent file
SEARCHED cosa.repo.doc_lint.markdown_scope.read_scope :: rs-43e47e4578 :: cosa.repo.doc_lint.doc_metrics._read :: RELATED :: the same read, raising from git, with a working-tree branch
SEARCHED cosa.repo.doc_lint.markdown_scope.read_scope :: rs-43e47e4578 :: cosa.repo.doc_lint.docs_only_diff._show :: RELATED :: the same read with a working-tree branch, private to its module
SEARCHED cosa.repo.doc_lint.markdown_scope.read_scope :: rs-43e47e4578 :: cosa.repo.doc_lint.ts_docs_only_diff._show :: UNRELATED :: answers bytes, for script files
SEARCHED cosa.repo.doc_lint.markdown_scope.read_scope :: rs-43e47e4578 :: cosa.repo.doc_lint.split_check.read_new :: RELATED :: reads at a revision or the tree, raising when absent
SEARCHED cosa.repo.doc_lint.markdown_scope.read_scope :: rs-43e47e4578 :: cosa.repo.doc_lint.split_check.read_old :: RELATED :: reads at a revision, raising when absent
SEARCHED cosa.repo.doc_lint.markdown_scope.read_scope :: rs-43e47e4578 :: cosa.agents.test_suite.repo_gates.run_doclint :: RELATED :: a caller, through markdown_keep
SEARCHED cosa.repo.doc_lint.markdown_scope.read_scope :: rs-43e47e4578 :: code_health.gate.markdown_keep :: RELATED :: the glue that calls the module for both gates
SEARCHED cosa.repo.doc_lint.markdown_scope.read_scope :: rs-43e47e4578 :: cosa.repo.doc_lint.markdown_scope.parse_scope :: RELATED :: a sibling in the scope module: parses the file's lines
RULING cosa.repo.doc_lint.markdown_scope.read_scope :: DISTINCT it parses the file and says when it is absent; the read itself is page_pairs.read_at :: reuse-receipt: 97310721a4b797f5 :: search: rs-43e47e4578
REUSE-OUTCOME 97310721a4b797f5 :: rs-43e47e4578 :: WROTE_NEW reads the scope file at a revision through page_pairs.read_at, parses it, and gives a notice when it is absent :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.repo.doc_lint.markdown_scope.scope_filter :: rs-2b6e172d87 :: cosa.repo.doc_lint.gate.is_record_exempt :: RELATED :: Lupin's own record rule over a fixed list of root files; the scope filter takes its pages and classes from the repo's file
SEARCHED cosa.repo.doc_lint.markdown_scope.scope_filter :: rs-2b6e172d87 :: cosa.repo.doc_lint.cli.run_linter :: RELATED :: gained the keep argument this callable is passed to
SEARCHED cosa.repo.doc_lint.markdown_scope.scope_filter :: rs-2b6e172d87 :: cosa.agents.test_suite.repo_gates.run_doclint :: RELATED :: a caller, through markdown_keep
SEARCHED cosa.repo.doc_lint.markdown_scope.scope_filter :: rs-2b6e172d87 :: code_health.gate.markdown_keep :: RELATED :: the glue that calls the module for both gates
SEARCHED cosa.repo.doc_lint.markdown_scope.scope_filter :: rs-2b6e172d87 :: cosa.repo.doc_lint.markdown_scope.class_of :: RELATED :: a sibling in the scope module: the class of one page
RULING cosa.repo.doc_lint.markdown_scope.scope_filter :: DISTINCT is_record_exempt is bound to Lupin's three record files and its own ruling; another repo's classes need their own filter :: reuse-receipt: 5ea64f1dc36d4823 :: search: rs-2b6e172d87
REUSE-OUTCOME 5ea64f1dc36d4823 :: rs-2b6e172d87 :: WROTE_NEW applies the five page classes to Lupin's findings, printing warn findings and dropping exempt and record allowances :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.repo.doc_lint.markdown_scope.ScopeError :: rs-b099339f42 :: cosa.repo.directory_analyzer.exceptions.ConfigurationError :: UNRELATED :: the directory analyzer's YAML configuration error
SEARCHED cosa.repo.doc_lint.markdown_scope.ScopeError :: rs-b099339f42 :: cosa.repo.branch_analyzer.exceptions.ParserError.__init__ :: UNRELATED :: the branch analyzer's diff parser error
SEARCHED cosa.repo.doc_lint.markdown_scope.ScopeError :: rs-b099339f42 :: cosa.repo.doc_lint.gate.refusal_line :: UNRELATED :: formats one refused finding
SEARCHED cosa.repo.doc_lint.markdown_scope.ScopeError :: rs-b099339f42 :: code_health.gate.markdown_keep :: RELATED :: the glue that calls the module for both gates
SEARCHED cosa.repo.doc_lint.markdown_scope.ScopeError :: rs-b099339f42 :: cosa.agents.test_suite.repo_gates.run_doclint :: RELATED :: the :8000 doclint step that uses the scope filter
SEARCHED cosa.repo.doc_lint.markdown_scope.ScopeError :: rs-b099339f42 :: cosa.repo.branch_analyzer.exceptions.BranchAnalyzerError.__init__ :: UNRELATED :: the branch analyzer's base error with a context dict
SEARCHED cosa.repo.doc_lint.markdown_scope.ScopeError :: rs-b099339f42 :: cosa.repo.branch_analyzer.exceptions.ClassificationError.__init__ :: UNRELATED :: the branch analyzer's line classifier error
SEARCHED cosa.repo.doc_lint.markdown_scope.ScopeError :: rs-b099339f42 :: cosa.repo.doc_lint.markdown_scope.parse_scope :: RELATED :: a sibling in the scope module: parses the file's lines
SEARCHED cosa.repo.doc_lint.markdown_scope.ScopeError :: rs-b099339f42 :: cosa.repo.doc_lint.markdown_scope.read_scope :: RELATED :: a sibling in the scope module: reads the file at a revision
SEARCHED cosa.repo.doc_lint.markdown_scope.ScopeError :: rs-b099339f42 :: cosa.utils.util.get_file_as_source_code_with_line_numbers :: UNRELATED :: prints a file with line numbers
RULING cosa.repo.doc_lint.markdown_scope.ScopeError :: DISTINCT a ValueError of this module, so both callers catch it with the setting errors :: reuse-receipt: e641bc4a89277df2 :: search: rs-b099339f42
REUSE-OUTCOME e641bc4a89277df2 :: rs-b099339f42 :: WROTE_NEW the error for a malformed scope file, a ValueError :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED code_health.gate.markdown_keep :: rs-96600d1028 :: lupin_mcp.reuse_harness.gitrepo.GitRepo.file_at :: UNRELATED :: a method of the harness's repository object
SEARCHED code_health.gate.markdown_keep :: rs-96600d1028 :: cosa.repo.doc_lint.markdown_scope.read_scope :: RELATED :: called here
SEARCHED code_health.gate.markdown_keep :: rs-96600d1028 :: cosa.repo.doc_lint.markdown_scope.scope_filter :: RELATED :: called here
SEARCHED code_health.gate.markdown_keep :: rs-96600d1028 :: cosa.agents.test_suite.repo_gates.run_doclint :: RELATED :: the :8000 doclint step that uses the scope filter
SEARCHED code_health.gate.markdown_keep :: rs-96600d1028 :: cosa.repo.doc_lint.doc_metrics._read :: UNRELATED :: reads a file at a revision or from the tree, raising when absent
SEARCHED code_health.gate.markdown_keep :: rs-96600d1028 :: cosa.repo.doc_lint.docs_only_diff._show :: UNRELATED :: reads a file at a revision or from the tree, private to its module
SEARCHED code_health.gate.markdown_keep :: rs-96600d1028 :: cosa.repo.doc_lint.markdown_scope.parse_scope :: RELATED :: a sibling in the scope module: parses the file's lines
SEARCHED code_health.gate.markdown_keep :: rs-96600d1028 :: cosa.repo.doc_lint.page_pairs.read_at :: RELATED :: reads a file at a revision; read_scope calls it
SEARCHED code_health.gate.markdown_keep :: rs-96600d1028 :: cosa.repo.doc_lint.reader_rig_run.read_at :: UNRELATED :: the same read for the reader rig, raising RunRefused when absent
SEARCHED code_health.gate.markdown_keep :: rs-96600d1028 :: cosa.repo.doc_lint.split_check.read_new :: UNRELATED :: reads a split page at a revision or from the tree
RULING code_health.gate.markdown_keep :: DISTINCT the one place both gates share for "no setting means no filter" and for printing the notice :: reuse-receipt: 885dcd21ff23f37f :: search: rs-96600d1028
REUSE-OUTCOME 885dcd21ff23f37f :: rs-96600d1028 :: WROTE_NEW joins read_scope and scope_filter for both gates and prints the notice :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED code_health.gate.scope_file_of :: rs-f655db9837 :: lupin_mcp.fleet_cap_ini_io.read_value_from_disk :: RELATED :: reads one key from the INI file on disk; scope_file_of calls it
SEARCHED code_health.gate.scope_file_of :: rs-f655db9837 :: lupin_mcp.fleet_cap_ini_io.locate_key :: UNRELATED :: the writer's lookup, which refuses where the hook must read as absent
SEARCHED code_health.gate.scope_file_of :: rs-f655db9837 :: cosa.repo.code_health_settings.markdown_scope_file :: RELATED :: called here, with the disk reader standing in for a configuration manager
SEARCHED code_health.gate.scope_file_of :: rs-f655db9837 :: cosa.rest.flow_ratio_settings._ini_value :: UNRELATED :: reads through a configuration manager with a fallback
SEARCHED code_health.gate.scope_file_of :: rs-f655db9837 :: cosa.repo.code_health_settings.check_relative :: RELATED :: the path check the setting's reader applies
SEARCHED code_health.gate.scope_file_of :: rs-f655db9837 :: cosa.repo.code_health_settings.CodeHealthSettingError :: RELATED :: the error a bad setting value raises
SEARCHED code_health.gate.scope_file_of :: rs-f655db9837 :: cosa.repo.code_health_settings.read_required_text :: UNRELATED :: reads a key that has no default; this one may be blank
SEARCHED code_health.gate.scope_file_of :: rs-f655db9837 :: cosa.repo.code_health_settings.repo_key :: RELATED :: builds the key name read here
SEARCHED code_health.gate.scope_file_of :: rs-f655db9837 :: lupin_mcp.fleet_cap_ini_io.find_definitions :: UNRELATED :: lists every line that defines a key, for the writer
SEARCHED code_health.gate.scope_file_of :: rs-f655db9837 :: lupin_mcp.fleet_cap_ini_io.pick_definition :: UNRELATED :: picks one definition by block, used inside read_value_from_disk
RULING code_health.gate.scope_file_of :: DISTINCT a hook shell may name no settings block, so it reads the file through read_value_from_disk and the shared reader :: reuse-receipt: 98a27bb608d10d3b :: search: rs-f655db9837
REUSE-OUTCOME 98a27bb608d10d3b :: rs-f655db9837 :: WROTE_NEW reads the scope setting for a hook from the INI file through read_value_from_disk and markdown_scope_file :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.repo.code_health_settings.optional_relative_path :: rs-7ac2032fa2 :: cosa.repo.code_health_settings.check_relative :: RELATED :: called here
SEARCHED cosa.repo.code_health_settings.optional_relative_path :: rs-7ac2032fa2 :: cosa.repo.code_health_settings.wiki_dir :: RELATED :: its body moved here, and it now calls this
SEARCHED cosa.repo.code_health_settings.optional_relative_path :: rs-7ac2032fa2 :: cosa.repo.code_health_settings.relative_paths :: RELATED :: the list form of the same read
SEARCHED cosa.repo.code_health_settings.optional_relative_path :: rs-7ac2032fa2 :: cosa.repo.symindex.librarian_tick.read_value :: UNRELATED :: reads one raw value fresh, without the path check
SEARCHED cosa.repo.code_health_settings.optional_relative_path :: rs-7ac2032fa2 :: cosa.repo.branch_analyzer.config_loader.ConfigLoader.get :: UNRELATED :: reads a dotted key from the branch analyzer's YAML file
SEARCHED cosa.repo.code_health_settings.optional_relative_path :: rs-7ac2032fa2 :: cosa.repo.code_health_settings.CodeHealthSettingError :: RELATED :: the error a bad setting value raises
SEARCHED cosa.repo.code_health_settings.optional_relative_path :: rs-7ac2032fa2 :: cosa.repo.code_health_settings.markdown_scope_file :: RELATED :: the setting that names the scope file
SEARCHED cosa.repo.code_health_settings.optional_relative_path :: rs-7ac2032fa2 :: cosa.repo.code_health_settings.read_text :: RELATED :: the raw read underneath
SEARCHED cosa.repo.code_health_settings.optional_relative_path :: rs-7ac2032fa2 :: cosa.repo.code_health_settings.repo_context :: UNRELATED :: assembles every setting and folder of one checkout
SEARCHED cosa.repo.code_health_settings.optional_relative_path :: rs-7ac2032fa2 :: lupin_mcp.code_health_onboard.check_values :: UNRELATED :: runs every per-repo reader during onboarding
RULING cosa.repo.code_health_settings.optional_relative_path :: EXTEND cosa.repo.code_health_settings.wiki_dir :: reuse-receipt: 0153e8034c7ae0f4 :: search: rs-7ac2032fa2
REUSE-OUTCOME 0153e8034c7ae0f4 :: rs-7ac2032fa2 :: EXTENDED cosa.repo.code_health_settings.wiki_dir :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.repo.code_health_settings.markdown_scope_file :: rs-d0e20c9b7e :: cosa.repo.code_health_settings.optional_relative_path :: RELATED :: called here
SEARCHED cosa.repo.code_health_settings.markdown_scope_file :: rs-d0e20c9b7e :: cosa.repo.code_health_settings.check_relative :: RELATED :: called through optional_relative_path
SEARCHED cosa.repo.code_health_settings.markdown_scope_file :: rs-d0e20c9b7e :: cosa.rest.routers._scope_registry.landed_relative_path :: UNRELATED :: the doc viewer's path guard
SEARCHED cosa.repo.code_health_settings.markdown_scope_file :: rs-d0e20c9b7e :: code_health.gate.scope_file_of :: RELATED :: the hook's reader of this same key, from the INI file on disk
SEARCHED cosa.repo.code_health_settings.markdown_scope_file :: rs-d0e20c9b7e :: cosa.repo.doc_lint.doc_metrics._read :: UNRELATED :: reads a file at a revision or from the tree, raising when absent
SEARCHED cosa.repo.code_health_settings.markdown_scope_file :: rs-d0e20c9b7e :: cosa.repo.doc_lint.docs_only_diff._show :: UNRELATED :: reads a file at a revision or from the tree, private to its module
SEARCHED cosa.repo.code_health_settings.markdown_scope_file :: rs-d0e20c9b7e :: cosa.repo.doc_lint.markdown_scope.class_of :: RELATED :: a sibling in the scope module: the class of one page
SEARCHED cosa.repo.code_health_settings.markdown_scope_file :: rs-d0e20c9b7e :: cosa.repo.doc_lint.markdown_scope.parse_scope :: RELATED :: a sibling in the scope module: parses the file's lines
SEARCHED cosa.repo.code_health_settings.markdown_scope_file :: rs-d0e20c9b7e :: cosa.repo.doc_lint.markdown_scope.read_scope :: RELATED :: a sibling in the scope module: reads the file at a revision
SEARCHED cosa.repo.code_health_settings.markdown_scope_file :: rs-d0e20c9b7e :: cosa.repo.doc_lint.ts_docs_only_diff._show :: UNRELATED :: reads script file bytes at a revision
RULING cosa.repo.code_health_settings.markdown_scope_file :: DISTINCT a named reader of one new key, over the shared optional_relative_path :: reuse-receipt: aceef10677ed6771 :: search: rs-d0e20c9b7e
REUSE-OUTCOME aceef10677ed6771 :: rs-d0e20c9b7e :: WROTE_NEW the reader of the markdown scope file key, one call to optional_relative_path :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

## Reuse review: file patterns the symbol index skips (plan section 6.3, step 3, row 3fc1300d)

A new per-repo key, `external repo <name> index exclude files`, holds path patterns relative to the repo root. The index spec carries them as skip_globs, and skip_rule matches each whole path with pathlib's full_match. The mobile app ships `tool/test_*.py`, which drops its pytest modules that sit beside the scripts in tool/.

SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.repo.code_health_settings.relative_paths :: RELATED :: called here; it reads the list and refuses an absolute entry or one with `..`
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.repo.code_health_settings.read_entries :: RELATED :: the comma-list read under relative_paths
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.repo.symindex.spec.spec_for :: RELATED :: builds the spec that carries the patterns
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.repo.symindex.spec.IndexSpec.__init__ :: RELATED :: gained skip_globs, which holds the patterns
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.repo.code_health_settings.CodeHealthSettingError :: RELATED :: the error a bad pattern raises
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.repo.code_health_settings.check_relative :: RELATED :: the path check relative_paths applies
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.repo.directory_analyzer.directory_scanner.DirectoryScanner._should_exclude_file :: UNRELATED :: matches file names for the line-count scanner, not configured repo paths
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.repo.code_health_settings.read_text :: UNRELATED :: reads one key as text, not a list
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.repo.code_health_settings.repo_settings :: RELATED :: now returns the patterns under index_exclude_files
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.utils.coverage_frame.is_omitted :: UNRELATED :: matches coverage's omit globs, which are written for absolute paths
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.rest.v2.source_document.validate_source_documents :: UNRELATED :: checks the source documents a job request names
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: lupin_mcp.reuse_tools.context_from_environment :: UNRELATED :: builds the reuse tools' repo context
SEARCHED cosa.repo.code_health_settings.index_exclude_files :: rs-f81511c096 :: cosa.rest.routers.docs_files._resolve_scoped :: UNRELATED :: the doc viewer's scope resolution
RULING cosa.repo.code_health_settings.index_exclude_files :: DISTINCT a named reader of one new key, over the shared relative_paths :: reuse-receipt: d05c2cead44434f6 :: search: rs-f81511c096
REUSE-OUTCOME d05c2cead44434f6 :: rs-f81511c096 :: WROTE_NEW the reader of the index exclude files key, one call to relative_paths :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

## Reuse review: the per-repo reuse start commits (plan section 6.3, step 3, row 9369bc30)

Two per-repo keys, `external repo <name> reuse merge gate since` and `reuse shortlist since`, give another repo the start commits Lupin's global keys give Lupin. The :8000 per-repo reuse step passes them to the gate as `--since` and `--shortlist-since`, which the gate reads even with `--since-merge-base`. Both ship blank, so no repo changes until it opts in.

SEARCHED cosa.repo.code_health_settings.optional_commit :: rs-3fe7407594 :: cosa.repo.symindex.librarian_tick.read_value :: UNRELATED :: reads one raw value fresh from the file, with no commit check
SEARCHED cosa.repo.code_health_settings.optional_commit :: rs-3fe7407594 :: cosa.repo.code_health_settings.read_text :: RELATED :: the raw read this calls
SEARCHED cosa.repo.code_health_settings.optional_commit :: rs-3fe7407594 :: cosa.repo.code_health_settings.reuse_shortlist_since :: RELATED :: a named reader that calls this
SEARCHED cosa.repo.code_health_settings.optional_commit :: rs-3fe7407594 :: cosa.repo.code_health_settings.reuse_merge_gate_since :: RELATED :: a named reader that calls this
SEARCHED cosa.repo.code_health_settings.optional_commit :: rs-3fe7407594 :: cosa.agents.io_models.field_validators.require_nonempty :: UNRELATED :: refuses a blank field; a blank key here means off
SEARCHED cosa.repo.code_health_settings.optional_commit :: rs-3fe7407594 :: cosa.repo.branch_analyzer.config_loader.ConfigLoader.get :: UNRELATED :: the branch analyzer's YAML lookup
SEARCHED cosa.repo.code_health_settings.optional_commit :: rs-3fe7407594 :: cosa.repo.code_health_settings.CodeHealthSettingError :: RELATED :: the error a bad commit raises
SEARCHED cosa.repo.code_health_settings.optional_commit :: rs-3fe7407594 :: cosa.repo.code_health_settings.repo_settings :: UNRELATED :: the index and wiki settings dict; the reuse commits are read where the gate runs
SEARCHED cosa.repo.code_health_settings.optional_commit :: rs-3fe7407594 :: lupin_mcp.reuse_needset.draft.SharedLedger.get :: UNRELATED :: a ledger lookup in the need-set drafts
SEARCHED cosa.repo.code_health_settings.optional_commit :: rs-3fe7407594 :: cosa.rest.flow_ratio_settings._ini_value :: UNRELATED :: a fallback read that never raises
SEARCHED cosa.repo.code_health_settings.optional_commit :: rs-3fe7407594 :: lupin_mcp.reuse_merge_gate.given_commit :: RELATED :: the same seven to forty hex check on Lupin's own keys and flags; this module sits below lupin_mcp and cannot import it
RULING cosa.repo.code_health_settings.optional_commit :: DISTINCT the per-repo reader layer, which raises the settings error naming the key; given_commit raises ValueError in the gate :: reuse-receipt: 8b43c452271462db :: search: rs-3fe7407594
REUSE-OUTCOME 8b43c452271462db :: rs-3fe7407594 :: WROTE_NEW reads one per-repo commit key, blank meaning off :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.repo.code_health_settings.reuse_merge_gate_since :: rs-727b9414e3 :: cosa.repo.code_health_settings.optional_commit :: RELATED :: called here
SEARCHED cosa.repo.code_health_settings.reuse_merge_gate_since :: rs-727b9414e3 :: lupin_mcp.reuse_merge_gate.read_since :: RELATED :: Lupin's own global key of the same meaning, read from the INI file
SEARCHED cosa.repo.code_health_settings.reuse_merge_gate_since :: rs-727b9414e3 :: lupin_mcp.code_health_onboard.check_values :: RELATED :: runs every per-repo reader during onboarding
SEARCHED cosa.repo.code_health_settings.reuse_merge_gate_since :: rs-727b9414e3 :: cosa.repo.code_health_settings.repo_settings :: UNRELATED :: the index and wiki settings dict
SEARCHED cosa.repo.code_health_settings.reuse_merge_gate_since :: rs-727b9414e3 :: lupin_mcp.reuse_merge_gate._git :: UNRELATED :: runs a git command
SEARCHED cosa.repo.code_health_settings.reuse_merge_gate_since :: rs-727b9414e3 :: cosa.repo.code_health_settings.read_text :: RELATED :: the raw read under optional_commit
SEARCHED cosa.repo.code_health_settings.reuse_merge_gate_since :: rs-727b9414e3 :: cosa.repo.code_health_settings.reuse_shortlist_since :: RELATED :: its sibling reader
SEARCHED cosa.repo.code_health_settings.reuse_merge_gate_since :: rs-727b9414e3 :: lupin_mcp.reuse_merge_gate.effective_base :: RELATED :: turns the commit into the base the gate reads from
SEARCHED cosa.repo.code_health_settings.reuse_merge_gate_since :: rs-727b9414e3 :: lupin_mcp.reuse_mcp_server._reuse_call :: UNRELATED :: the reuse server's call wrapper
SEARCHED cosa.repo.code_health_settings.reuse_merge_gate_since :: rs-727b9414e3 :: cosa.repo.doc_lint.range_gate.committed_epoch_text :: UNRELATED :: reads the doc-lint epoch file at a commit
RULING cosa.repo.code_health_settings.reuse_merge_gate_since :: DISTINCT a named reader of one new key, over the shared optional_commit :: reuse-receipt: 51f2fc4bd94782b3 :: search: rs-727b9414e3
REUSE-OUTCOME 51f2fc4bd94782b3 :: rs-727b9414e3 :: WROTE_NEW the reader of the repo's reuse merge gate since key, one call to optional_commit :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED cosa.repo.code_health_settings.reuse_shortlist_since :: rs-400f30aff3 :: lupin_mcp.reuse_merge_gate.read_since :: RELATED :: reads Lupin's global reuse shortlist since key
SEARCHED cosa.repo.code_health_settings.reuse_shortlist_since :: rs-400f30aff3 :: cosa.repo.code_health_settings.optional_commit :: RELATED :: called here
SEARCHED cosa.repo.code_health_settings.reuse_shortlist_since :: rs-400f30aff3 :: cosa.repo.code_health_settings.reuse_merge_gate_since :: RELATED :: its sibling reader
SEARCHED cosa.repo.code_health_settings.reuse_shortlist_since :: rs-400f30aff3 :: cosa.repo.code_health_settings.read_text :: RELATED :: the raw read under optional_commit
SEARCHED cosa.repo.code_health_settings.reuse_shortlist_since :: rs-400f30aff3 :: cosa.agents.test_suite.repo_gates.run_reuse :: RELATED :: passes the commit to the gate
SEARCHED cosa.repo.code_health_settings.reuse_shortlist_since :: rs-400f30aff3 :: cosa.repo.code_health_settings.repo_settings :: UNRELATED :: the index and wiki settings dict
SEARCHED cosa.repo.code_health_settings.reuse_shortlist_since :: rs-400f30aff3 :: lupin_mcp.reuse_merge_gate.run :: RELATED :: judges SEARCHED lines on the shortlist after the commit
SEARCHED cosa.repo.code_health_settings.reuse_shortlist_since :: rs-400f30aff3 :: lupin_mcp.code_health_onboard.check_values :: UNRELATED :: the onboarding check, which this does not change
SEARCHED cosa.repo.code_health_settings.reuse_shortlist_since :: rs-400f30aff3 :: cosa.repo.doc_lint.range_gate.committed_epoch_text :: UNRELATED :: reads the doc-lint epoch file at a commit
SEARCHED cosa.repo.code_health_settings.reuse_shortlist_since :: rs-400f30aff3 :: cosa.repo.code_health_settings.CodeHealthSettingError :: RELATED :: the error a bad commit raises
RULING cosa.repo.code_health_settings.reuse_shortlist_since :: DISTINCT a named reader of one new key, over the shared optional_commit :: reuse-receipt: db802bb674d886a1 :: search: rs-400f30aff3
REUSE-OUTCOME db802bb674d886a1 :: rs-400f30aff3 :: WROTE_NEW the reader of the repo's reuse shortlist since key, one call to optional_commit :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3

SEARCHED lupin_mcp.reuse_merge_gate.given_commit :: rs-4f5b4a2f99 :: cosa.agents.io_models.field_validators.require_nonempty :: UNRELATED :: refuses a blank field; blank here means no commit
SEARCHED lupin_mcp.reuse_merge_gate.given_commit :: rs-4f5b4a2f99 :: cosa.repo.code_health_settings.optional_commit :: RELATED :: the same check in the settings layer, which raises the settings error
SEARCHED lupin_mcp.reuse_merge_gate.given_commit :: rs-4f5b4a2f99 :: cosa.agents.io_models.xml_models.ReceptionistResponse.validate_answer_not_empty :: UNRELATED :: a model field check
SEARCHED lupin_mcp.reuse_merge_gate.given_commit :: rs-4f5b4a2f99 :: lupin_mcp.reuse_needset.schema._text :: UNRELATED :: tests for a non-empty string
SEARCHED lupin_mcp.reuse_merge_gate.given_commit :: rs-4f5b4a2f99 :: lupin_mcp.reuse_needset.source_at.full_sha :: UNRELATED :: asks git for the full sha; this only checks the text
RULING lupin_mcp.reuse_merge_gate.given_commit :: DISTINCT the check read_since did inline, moved out so the command-line flags share it; read_since now calls it :: reuse-receipt: b57ebb87ad63f992 :: search: rs-4f5b4a2f99
REUSE-OUTCOME b57ebb87ad63f992 :: rs-4f5b4a2f99 :: WROTE_NEW checks a commit given by a flag or a key; read_since now calls it :: src/rnd/v0.2.3/2026.11.09-abstracted-source-code-duplication-and-reuse-services/2026.11.09-abstracted-source-code-duplication-and-reuse-services.md#6.3-step3
