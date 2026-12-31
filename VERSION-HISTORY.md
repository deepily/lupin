# Version history — archive

One-paragraph summaries of earlier releases, then their full narratives.

**The current release's entry lives in [README.md](README.md).** Only the newest version is kept there; everything before it is moved here as each release ships.

The current release's full narrative is in [WHATS-NEW.md](WHATS-NEW.md); the narratives for earlier releases are below, under "Full release narratives". For the older per-feature changelog (v0.1.5 and earlier, in bulleted detail), see [CHANGELOG.md](CHANGELOG.md).

---

**The trust system is obsolete as of v0.2.4** and is removed in v0.2.5: [decision record](src/docs/decisions/2026.11.29-trust-system-removed.md). Entries below are left as written.

**v0.2.5** (29 November – 6 December 2026) — Lupin's code-health tools now run on a second repository. They are the duplicate check, reuse review, wiki librarian, search vectors, shadow audit and doc lint, and they cover lupin-mobile (Dart) and the kernel repos. They became an installable package that any registered repository takes on with one command ([how-to](src/docs/code-health-onboarding.md)). Each seat now publishes what it is doing to a fleet map in both clients. The trust system was retired, and one approved-job door replaced the podcast-for-Rick doors. All 15 rows of the merge pyramid passed on 6 December, with server start-up coverage folded into the 100% gate.

**v0.2.4** (17 – 29 November 2026) — it measured whether the decision proxy can forecast Rick's answers well enough to act on them. Most added context did not help, and on yes/no questions always answering yes still beats the predictor. Haiku forecasts whole answers better than the old baseline. A principle learner was built, with frozen gold labels and a judge that scores forecasts by meaning. Those results are the case for retiring the trust system in v0.2.5. The test VM can now be promoted from the jobs page with Run now. All 15 rows of the merge pyramid passed on 29 November.

**v0.2.3** (4 – 17 November 2026) — finished three things v0.2.2 left open. The decision proxy's 18 known defects were fixed and its trust model became a setting, with plain counting the default. The reuse backlog was judged: saved rulings rescued, Opus judging the rest under a daily budget, and 356 duplicate-check findings triaged. All 24 background jobs got a switch the running job honours. Both web clients show one merged jobs list, and the backup shrank from 22.3 GB to 5.3 GB.

**v0.2.2** (30 September – 3 November 2026) — check for existing code before writing new code. Before a seat writes a new function, can it find out whether one exists? It built a wiki of 696 capability pages written from the code, and lookup tools that search it. It also built a **reuse gate** that refuses a merge whose new definitions carry no lookup record. Enforcement began on 3 November. A daily duplicate check now files what it finds, and coverage reached 100% across the whole frame. A docstring sweep took 29,838 lint findings to 0 behind a new `doclint` gate. The measurements of the checker itself were reported as found, including the negative ones.

**v0.2.1** (29 August – 30 September 2026) — a month of follow-up to CJ Flow v2, in six areas. The legacy queue doors were retired: `POST /api/v2/submit` is the one intake, and the old doors answer 410 naming their replacement. The multiplexer UI reached parity with the legacy notifications page. A live console streams seat transcripts. The doc viewer downloads, uploads and plays media. The fleet task store and arbiter were hardened, and the merge gates tightened.

**v0.2.0** (3 – 29 August 2026) — drove the vague-request demo path end to end. The request was "make me a podcast about that thing I was researching". It also gave podcast and presentation approval gates a **fail-open** timeout that discloses up front that silence continues. Its second half turned the instruments on themselves. Every test tier now names the tree its green was earned on. The coverage frame widened from `cosa` alone to six packages entered by directory path, pulling ~40,581 previously invisible lines into the denominator. A `--cov` run that cannot attribute its own number is refused outright.

**v0.1.9** (June–August 2026) — LanceDB → PostgreSQL + pgvector cutover across four lanes (models/Alembic, eight per-table repositories behind a runtime backend flag, consumer routing, ~202k-vector backfill), with dual-engine equivalence proven and exact scan chosen over HNSW; a 90.46 GB → 1.07 GB LanceDB rebuild reclaiming ~89 GB beforehand. GCP deployment made operator-usable: CPU-VM app restore verified end to end, GPU model server split onto Cloud Run, IAP browser tunnel, live fleet arbiter on the VM, bring-up runbook, and a 38-hour embeddings outage closed by decoupling one key file serving two incompatible authorities. Fleet liveness hardened against a notification flood, a tmux fleet-killer, a Stop-phase turn wedge, and a family of arbiter false positives. Task store gained `task_edit`, `task_reassign`, post-terminal amendment of closed rows, self-expiring row parking, and an unscoped-query guard. TypeScript multiplexer reached legacy parity (724 TS test cases, 100% c8). Instrument rigor formalized: hash-chained tier-run attestation ledger, first execution of 8,799 previously-ungated CoSA tests, bridge-contact and import-discipline guards. Mistral Small 3.2 24B stood up on GPU1; `DEEPILY_DATA_DIR` moved runtime state out of the repo; embedding-regeneration pipeline built for all 578,364 logged texts. 24,042 tests.

**v0.1.8** (May–June 2026) — Self-managing fleet, ready for the cloud. Unified task store as the single source of truth for owed work, read by the Stop-hook self-poke, the `:8001` fleet arbiter, and a human UI card, with honored heartbeat holds and the store-only cutover retiring the legacy transcript mirror. Manager/worker fleet lifecycle: worktree-isolated crews, a review queue, merge-on-approval, and continuity-preserving mementos. Notification-native AI↔AI DMs with inline bodies (~18× cheaper than the retired claim-check path). JS→TS multiplexer migration behind a hard 100% c8 gate. Podcast, Presentation, and Deep Research migrated from the firewalled Anthropic SDK to in-process bounded Claude Code. Alembic migration integrity: true baseline migration, ORM-drift reconciliation, hermetic idempotency regression tests. GCP cloud-test deployment validated end to end via IAP tunnel.

**v0.1.7** (April–May 2026) — Multi-session voice cockpit. Per-session voice personas with chorus-mode disambiguation, overflow pool, `/clear`+`/compact` preservation, and `request_persona` MCP tool. Inter-session commons: cross-session blackboard, DMs, and async/sync questions surfaced in a live Recent Activity stream + broadcast panel. Manager-spawned headless reviewer sessions (`spawn_sessions` / `dismiss_sessions` / `list_spawned_sessions`) automating cascaded plan-review. Speakerphone mode (solo/chorus) replacing conversation mode with a per-turn hook rider. Notifications UI rebuilt as a TypeScript multiplexer behind a 100% c8 coverage gate. Multi-repo doc viewer with path-prefix scope routing, JWT gate, secrets blocklist, and source-code + image rendering. CJ Flow async multi-lane: agentic ThreadPoolExecutor pool, ghost-job sweeper, ApiResourceManager rate limiting, and `pool-status` endpoint. Bounded-CC zero-per-token billing empirically confirmed; BFE/TFE migrated. Heartbeat-poker liveness abstraction. WS reconnect circuit-breaker. 100% line+branch+function coverage adopted as a Lupin-wide merge gate.

**v0.1.6** (April 2026) — Presentation Generator agent (multi-phase outline → elaborate → render → deliver, 8 phases). CJ Flow persistence: PostgreSQL write-through for todo/running/done queues with startup recovery, timed execution + monopolize + pause flags, and Job History UI (5th collapsible section with time-window filter). Auto-recovery agent family: Bug Fix Expediter and Test Fix Expediter with Claude Agent SDK worktree isolation and Resume-with-overrides UI. Playwright E2E suite expanded from ~100 to 357 tests across 8 phases, including 12-page visual regression with deterministic font rendering. Dual-container test architecture (`lupin-rest-test` on `:8000`). `set_session_topic()` MCP tool for stop-hook context. Graceful STT degradation (server starts without GPU). Claude Agent SDK config migration to INI keys. 3,549+ unit tests.

**v0.1.5** (March 2026) — Voice-first human-in-the-loop. Full voice loop inside Claude Code via 6 system hooks + cosa-voice MCP. Trust-aware Decision Proxy with Universal Prediction Engine, Bayesian Beta-Bernoulli trust, Thompson Sampling, and conformal prediction. Credential consolidation. Stable session identity architecture. 2,075+ tests.

**v0.1.4** — cosa-voice MCP server, SWE Team Agent, Calculator Agent, CRUD Agent, Notification Proxy, 881 to 1170 unit tests, 39,871 training examples, local GPU embeddings

**v0.1.3** — CJ Flow agentic job system, Deep Research + Podcast agents, Claude Agent SDK integration, JWT WebSocket auth, 100% test coverage

---

## Full release narratives

The narrative highlights for earlier releases, newest first, as they were written.

### What's New in v0.2.5 — code health in a second repo, code health as a package, and a map of the fleet

v0.2.5 ran from 29 November to 6 December 2026: 825 commits (790 without merges) across 1,924 files. It took Lupin's code-health tools out of Lupin. They now run on the lupin-mobile app and on the kernel repos, and any registered repo can install them with one command. Alongside that it added a fleet map, retired the trust system, and replaced the podcast-for-Rick doors with one approved-job door.

- **The code-health tools run on a second repo.** They run on lupin-mobile as well as Lupin, with Dart support. They are the duplicate check, reuse review, wiki librarian, search vectors, shadow audit and doc lint. Every job card names the repo it serves.
- **Code health is an installable package.** One command, `python -m lupin_mcp.code_health_onboard`, registers a repo and sets up its hooks and scheduled jobs. The steps are in [code-health-onboarding.md](src/docs/code-health-onboarding.md). A per-repo merge gate runs doc lint and the reuse gate on the `:8000` test server.
- **Kernel onboarding.** The unified-headless-wrapper kernel and its builder come under the code-health tools. A pre-deploy check blocks a test-VM deploy whose settings lack one the kernel requires.
- **Fleet map.** Each seat publishes a short report of what it is doing. An overlay in both web clients matches those reports against fleet state and the task store, and a "blocked on me" pop-up messages the manager.
- **Trust system retired.** Its code, pages, settings, tests, docs and two database tables are gone ([decision record](src/docs/decisions/2026.11.29-trust-system-removed.md)).
- **One approved-job door.** It replaces `podcast_for_rick` and its three old doors: a yes on a card starts that card's job.
- **Action-required cards sit above the open pane** in horizontal layout, instead of replacing the abstract or document, in both clients.
- **Tests and gates.** Flaky and order-dependent tests were fixed. The PR gate runs 15 steps, and its coverage now includes the test server's own start-up code.

**The full pyramid**

All 15 rows of the merge pyramid passed on 6 December. Unit gave 52,022 passed, cosa 10,969, TypeScript 7,187, e2e half A 617, half B 607 and integration 494. Coverage was 100% of 124,863 Python statements and 36,506 branches, including the test server's start-up code.

### What's New in v0.2.4 — forecasts measured against real answers, a principle learner with a judge, and a test VM you can promote with one button

v0.2.4 ran from 17 to 29 November 2026: 1,496 commits (1,173 without merges) across 1,451 files. It asked whether the decision proxy can forecast Rick's answers well enough to act on them. It measured that against real answers. Most added context did not help, and on yes/no questions always answering yes still beats the predictor. A second line of work built a principle learner, gold labels to grade it, and a judge to score forecasts by meaning. Those measurements are the evidence for retiring the trust system in v0.2.5.

**Online preference learning, measured**

- **The replay base fixed first**. 2,306 of 3,608 past asks had no question vector, so only 1,302 could be replayed. All 3,608 now carry vectors from one encoder version.
- **Context arms compared**. Of 1,083 asks the question alone gets 392 right. Adding the answer gets 384. Adding the options gets 392, adding history 389, and adding principles 358. No added context helps.
- **The yes/no baseline still wins**. Always answering yes beats the predictor on yes/no questions in every column of the four-column report.
- **Whole answers forecast by a model**. Over the 1,926 cards of record, Haiku forecasts 1,248 full answers right against 1,072 for the old baseline. On 500 cards drawn before any call, Haiku, Sonnet and Opus score 65.6%, 66.2% and 66.6%; the model choice is still open.
- **Multiple choice**. 372 of 1,154 answered cards carry only typed write-ins and cannot be scored. On the 782 that can, Haiku is right 83.8% of the time, against 81.2% for always picking the recommended option.
- **Behind switches**. Phases six, seven, eight and twelve of the remediation plan landed. Phases six and seven are on for live measurement; phase eight and the three-way forecast record in shadow.
- **Joins that work**. Proxy decision rows now carry the id of the notification that asked. Before the fix, 0 of 70,583 rows joined.

**The principle learner and its judge**

- **Principles extracted**. The extractor was tested live and files principles under 14 headings Rick approved. An archive replay of 1,926 asks stopped at 1,000 when principles passed their limit, and Rick ruled to stop before the second layer. The paper is in `src/rnd/v0.2.4/2026.11.17-principle-learner-research/`.
- **Gold labels**. Two AI readers labelled 856 items and agree on 829 (kappa 0.957). Rick labelled a blind share on an offline page. The labels are frozen, with a 257-item held-back slice.
- **A judge that reads meaning**. The meaning labeller scores kappa 0.920 untuned and 0.937 tuned on the held-back slice. Given the question, the judge passes 65 of 107 right yes forecasts and catches 41 of 45 wrong ones on the seen sample. It missed validation on yes answers, so its wording is still being reworked.

**The trust system: measured, then planned for retirement**

- Four trust defects were fixed, and a survey of the trust data asked what it is worth. The [retirement plan](src/rnd/v0.2.4/2026.11.29-trust-system-retirement-plan.md), with Rick's five rulings, removes the code, pages, settings, tests, docs and two database tables in v0.2.5.
- An end-to-end plan for connecting learning, trust and principles is in `src/rnd/v0.2.4/2026.11.28-learning-loop-end-to-end-plan.md`.

**Reuse and code health**

- **Duplicate-check findings fixed**. The 33 fixes from 16 November merged, and 70 new findings were ruled, with 7 fixes merged.
- **The reuse gate green**. Its refusals went from 404 to 0 across all lanes. All 260 rulings made while the lookup service was down were looked up again.
- **A plan for a second repo**. The code-health method is specified for a second repository in two waves, with Rick's six rulings.

**Platform and operations**

- **Run now for the test VM**. The jobs page's Run now button hands the daily test promotion to a watcher on the host, since a server container cannot run it. The promotion itself was fixed and promoted the VM on 28 November.
- **Guards on unit tests**. Unit tests can no longer reach the real database or a live server. A failed promotion step keeps its output.
- **Database safety**. After an unnamed delete removed 1,559 rows, 1,531 were restored from the backup and statement logging was turned on.
- **Housekeeping**. Lupin's session files moved to their own folder. A stranded 24 MB copy of an old mobile build was deleted. A read-only login check stops a failed login being read as a plan limit.

**The full pyramid**

All 15 rows of the merge pyramid passed on 29 November. Unit gave 50,129 passed, cosa 11,698, TypeScript 6,980, e2e half A 582, half B 613 and integration 496, with coverage at 100%.

### What's New in v0.2.3 — a decision proxy that learns, the reuse backlog judged, and the background jobs under one switchboard

v0.2.3 ran from 4 to 17 November 2026: 1,098 commits (823 without merges) across 2,027 files. It took three things v0.2.2 left open and finished them. The decision proxy's 18 known defects were fixed, and its trust model became a setting. The reuse checker's backlog was judged and acted on, with the last of it still being judged. Every background job was put behind a switch the owner can see and flip.

**The decision proxy**

- **Eighteen defects fixed**. All 18 numbered defects from the list in the v0.2.2 explainer are closed, each reviewed before it landed. They include organic decision rows, and an error-rate feature and demotion for the regression model. Calibration is conformal on out-of-sample predictions, free-text accuracy is true cosine, and multiple-choice and batch answers are scored. The admin guide now matches the code.
- **A trust model you can choose**. The trust model is a setting with three choices: a plain count, a beta model, or a Bayesian logistic regression. The default is still the plain count. The regression is fed from decisions a person has ratified, and its state is kept in the database.
- **Accuracy not yet re-measured**. Nobody has re-run the accuracy report since the fixes, so this release claims no new accuracy figure. The [online preference-learning explainer](src/rnd/v0.2.3/2026.11.16-online-preference-learning-pm-explainer.md) says what is and is not measured.
- **One strategy builder**. The SWE team, the bug-fix expediter and the decision proxy now build their strategies through the same code.

**The reuse backlog judged**

- **Rulings for the backlog**. Rulings already saved were rescued first. Opus then judges the remaining definitions under a daily budget, and that work continues after this release. Every ruling names the model that made it. A back-fill closed the gap of definitions that had no outcome line.
- **The duplicate-check findings triaged**. Seats worked through 274 functions on 14 November and 356 findings on 16 November. Of the 356, 323 were distinct, 14 were duplicates and 19 should extend an existing symbol. The fixes for those 33 follow this release.
- **A wider search**. The reuse search now expands each need before it searches, with 128 candidates per query and a fusion depth of 512. On whole lists it finds between 101 and 122 of the 124 known answers.

**Background jobs under one switchboard**

- **A switch on every job**. All 24 jobs in the registry have a switch, and the running job honours it. This was checked live on 14 November.
- **Plain descriptions**. Every job's card opens with a short description of what the job does.
- **One jobs list**. Both web clients show one merged list of jobs, in place of the separate scheduled-jobs list.
- **Quieter workers**. Worker seats no longer speak routine updates by default. Urgent notices are still spoken.

**Platform and operations**

- **A test server on the cloud machine** for tests that change data, with a deploy that checks itself.
- **A smaller backup**. The backup went from 22.3 GB to 5.3 GB. The database dump is compressed, input and output rows no longer store embeddings, and notification vectors are cleared.
- **A merge queue for managers**.
- **Self-cleaning job worktrees**. A test-fix job's worktree removes itself once git no longer records it.

### What's New in v0.2.2 — check for existing code before writing new code

v0.2.2 ran from 30 September to 3 November 2026. It asked one question: **before a seat writes a new function, can it find out whether one already exists**? The answer has three parts: a map of the code, tools that search it, and a merge gate that holds every seat to using them. The branch also measured how well the checker works, and it reports the weak spots as found.

**Reuse before you write**

- **A wiki of the code, written from the code**. About 670 capability pages now describe what each package does and how its parts fit together. A lint check fails when a page falls out of step with the code it describes.
- **Lookup tools every seat can call**. Before writing a definition, a seat asks whether something like it already exists. The tools search an index of every symbol and rank the candidates by meaning. A judging model then picks the ones that do the same job.
- **A merge gate that enforces it**. Every new function, method or class needs a short record of the lookup and its decision. The decision is duplicate, extend an existing symbol, or distinct and why. The gate refuses a merge without one, runs in seconds, and is switched on.
- **A nightly duplicate check**. Each night a job compares the day's new definitions against the rest of the tree, and files what it finds for triage. Its first pass found 41 candidates, and 4 were real duplicates, fixed the same day.

**Measuring the checker against ground truth**

- **Ground truth labelled by a person**. A labelling page let the owner mark 222 pairs of definitions as the same job or not. Every claim about the checker is scored against that set.
- **What helps, and what does not**. A one-line statement of purpose on each definition is what lets a duplicate be found at all. The judging model is the weak stage. On real pairs it ranks well enough to use. Inside a full candidate list, though, it cannot yet tell a duplicate from a look-alike, and that finding sets the next round of experiments.

**Code and docs that stay clean**

- **Docstrings rewritten, and kept that way**. Older model output had filled the docstrings with emphasis, history and references nobody could follow. The [documentation rewrite plan](src/rnd/v0.2.2/2026.09.30-lupin-af-documentation-rewrite-plan/2026.09.30-lupin-af-documentation-rewrite-plan.md) measures how often, with before-and-after examples. A sweep rewrote 3,485 docstrings and took lint findings from 29,838 to 0. A commit gate now stops them coming back.
- **Copy-pasted code merged**. Near-identical copies became shared helpers, which cut the exact clone groups from 129 to 34.
- **A higher test floor**. Coverage was measured at 100% across the whole frame. The unit suite grew from about 27,700 tests to about 43,200, and now runs in parallel. Documentation lint, the reuse check and the Docker smoke tests joined the merge gates.

**Following the project, and steering it**

- **Any document becomes a podcast in one click**. The doc viewer turns an explainer into a narrated episode, so the code and its plans can be followed by ear. Episodes can also be published to Google Drive.
- **One click to approve**. Cards carry links that approve a held task, approve a whole list, or raise one task to top priority. Each link shows a preview first. The fleet's skeleton-crew mode is now a switch in the web clients.
- **Smaller fixes in the clients**. Keep place now holds your scroll inside every card, and audio can no longer play for the wrong request.

**Platform**

- **One server image, on the current agent SDK**. Both servers run one rebuilt image. It carries the current Claude Agent SDK and the same Claude Code version as the host.
- **Tighter access**. The app reaches the database through its own role, with no password in its environment, and the database listens only locally. Guards stop one session from killing another's processes or answering another user's card.
- **A cloud test machine on Vertex**. The cloud test machine now reaches Claude through Google's Vertex service.

---

### What's New in v0.2.0 (dev) — the demo that had to survive a real room

v0.2.0 (August 2026) was in progress on `wip-v0.2.0-2026.08.03-present-and-demo`. One question drove the platform: **can you hand Lupin a vague spoken request and get a finished artifact back, live, in front of people**?

Rehearsal answered "not yet" repeatedly, and that was the value. Nearly every item below was found by *driving the path*, not by reading the code.

- **The vague-request demo path, driven end to end**. Say "make me a podcast about that thing I was researching". The Runtime Argument Expeditor notices what you didn't say and asks by voice. Document disambiguation now fires on the **first** turn when two documents match, rather than after a wasted round trip. The fuzzy matcher got a shared keyword pre-filter and a hard cap. The search-paths key was emptied after `/src` was found to be drowning the matcher with 6,670 candidates before it ever read the description.
- **Human approval gates that fail open, and say so**. Podcast and presentation gates now wait 600 seconds and then resolve to their default. The prompt discloses up front that silence continues. This was proven live on `:8000` in both directions, human-answered and silent-timeout. The harness refuses to fire into a monopolizer-locked server, and it reports a job's real state on timeout instead of a bare "timed out".
- **Listen where you are**. A floating in-tab podcast overlay ("Play Here") plays a finished episode without leaving presentation mode. Real audio playback is asserted under a genuine click gesture, rather than mere element presence.
- **Presentation slide-count control**. An author-set slide count now overrides the duration formula. Large decks are chunked up front behind a pinned progress bubble. A truncation detector was found **failing open**: an unknown `stop_reason` was being read as "completed", so a clipped deck reported success.
- **Cross-session message compression (arm 4)**. The fleet's own DM traffic became the subject. The work had a two-arm verbosity pilot (blind vs. rejecting at 150 words) and a quality judge. Then came a **literal freeze protocol**: extract, placehold, validate, restore. With it a lossy rewrite can never corrupt a line number or a commit sha. It has 494 tests, and the identity round-trip is byte-exact on all 2,951 real messages. Every guard was proven by reverting it and watching the suite go red. The plan's original placeholder format was measured and rejected: it would have *added* 36,921 tokens before compressing a word.
- **Root causes that were not where anyone looked**. An empty podcast script traced to a curly brace in the model's closing remarks. A demo-line crash traced to that same morning's label fix. Spanish prosody was **refuted** as marker loss; it was a measurement bug. A "safety net that had never run" and a "bug that was never in the code" both got written up. A wrong premise costs more than a wrong fix.
- **Ungated tests, found and closed**. 24 disambiguation tests were guarded by nobody. Three permanently-red tests were closed, along with a catalogue that had been teaching the wrong cause. An unrestored `importlib.reload` was contained after it 500'd tests roughly 150 files later.
- **Fleet housekeeping**. 33 stray heartbeat holds were swept, and the rule against them was already written. The arbiter was fixed so it can see the hold it is poking through. A DM pilot that looked dead turned out to have an expired schedule.
- **Every green now states the tree it was earned on**. A test result used to name a pass rate and nothing about the code it ran against. Each tier now reports the sha it **started** on as well as the one it ended on. So a run that straddles a mid-run commit says `TREE MOVED MID-RUN` instead of quietly averaging two trees. The node tiers emit it from the same code as the pytest tiers. Coverage figures now expire when the tree moves, because a number counted off one tree is a census, not a property.
- **The coverage frame was widened to include the things it had never been able to see**. The denominator was `cosa` alone, leaving **~40,581 lines across 85 files** outside every measurement. Those lines are the heartbeat/Stop-hook, the MCP server, and the arbiter, the three surfaces fleet liveness actually runs on. Meanwhile `--cov-fail-under` passed green. Six packages now enter by **directory path, not package name**. Name-based scoping only counts a file once something imports it. So an un-exercised module stays invisible precisely when it matters most. Honest baseline **98.46%**. The same sweep found ~610 statements of **CPython's own `json` module** sitting inside our denominator.
- **A coverage figure nobody can attribute is now refused outright**. Every session wrote the same repo-root `.coverage`, which pytest-cov erases at startup. So a long run and a short one silently ate each other. One tier reported **96.59%, green and false**, with ~28,000 statements gone from the denominator. The vanished files were the worse-than-average ones, so the mean went **up** while nothing improved.
- **Cancelled jobs came back from the dead**. Cancelling a queued job only mutated the in-memory queue, and the ledger row stayed `pending`. The restore query selects exactly `pending`, so the next restart handed the job back and ran it. Measured on a **metered 105-minute evaluation** that had been cancelled *because* its slot was wrong. Fixed at all three delete doors, with the guard scoped so a normal completion is never mislabelled as a cancellation.
- **Two venues, two databases, and a host shell reads the wrong one**. Neither container sets `DB_NAME`. So a plain host shell inherits the *Development* block and queries **dev**, even when the job being chased ran on the test server. The empty answer it returns looks just like *"these jobs are never persisted"*, which is false. An empty result from the wrong box is not evidence.
- **A conftest loaded twice, and every network guard in the repo was inert**. Guard state lived in a module that pytest loaded as two separate objects. So the marker was written into one dictionary while the socket patch read another. The consequence was hidden behind a green suite. **Every `allows_outbound_network` marker in the repo did nothing on a whole-directory run**, including the guard's own sandbox. Two things about it remain unexplained, and are stated as such rather than papered over.
- **V1 excised, and the smoke suite rehabilitated**. Seventeen files, the marker, the compose pair and a pinned worktree went in one deliberate pass. The edges the plan had missed were written down. Nine smoke files were found testing things the product had renamed or replaced. The multiplexer smoke tests turned out never to have got past the login screen.

---

### What's New in v0.1.9 — off LanceDB, onto the cloud, and instruments you can believe

v0.1.9 (June–August 2026) replaced the vector store under the whole platform and moved Lupin onto a real GCP deployment. It spent a lot of its effort on a less glamorous question: **how do you know a green test is telling the truth**?

- **LanceDB → PostgreSQL + pgvector, live**. The vector store was swapped out in four lanes. They were ORM models + Alembic migration, eight per-table repositories behind a runtime backend flag, consumer routing, then the backfill. Cutover ran on 7 July 2026, and ~202,000 vectors were backfilled. Dual-engine equivalence was proven against the legacy call sites. Exact scan was chosen over HNSW once the keystone table turned out to be 97.2% duplicate vectors. `vector store backend = postgres` is live on both servers with a one-flag rollback still in place. Beforehand, the 90.46 GB LanceDB table with the broken version chain was rebuilt to 1.07 GB. That reclaimed ~89 GB, with all 176,877 rows preserved.
- **GCP deployment went from "validated" to operator-usable**. The CPU-VM app-restore arc completed and was verified end to end (an MTU 1500→1460 mismatch was the last blocker). The GPU model server was costed and split onto Cloud Run. The VM got an IAP browser tunnel, a live fleet arbiter, repo-sync tooling, its own pgvector bring-up, and a written bring-up runbook. A 38-hour `/embeddings/generate` outage was closed by separating one key file. That file had been serving two consumers with incompatible authorities. The defect was invisible on the dev box precisely because dev's two values coincided by accident.
- **Fleet liveness, hardened by measurement rather than by guessing**. Each of these was root-caused and fixed: a 3,000-notification flood and a tmux fleet-killer. So was a Claude Code Stop-phase wedge (a fire-and-forget `notify()` that hung a turn for 54 minutes). So were arbiter double-delivery, DM double-stamping, ping storms, phantom blocks, and advisory loop-fire. The heartbeat-hold janitor's sweep reach went from 4 holds to 44 once it was pointed at the right root.
- **The unified task store grew verbs and guards**. `task_edit` and `task_reassign` shipped. A closed row can now carry a post-terminal addendum, so a gate verdict written after a worker self-closes has somewhere to go. Rows can be *parked* with a self-expiring chase, so the owed-work count stops being fiction. A bare unscoped board query now hard-fails with an educational error, instead of dragging the whole fleet's history back.
- **The TypeScript multiplexer reached parity and shipped**. An adversarial gap matrix, a layout-parity oracle, and focus-bar parity work closed the distance to the legacy notifications UI. It has 724 TypeScript test cases across 114 files, still behind a hard 100% c8 gate on lines, branches, and functions.
- **Instrument rigor became a first-class discipline**. A hash-chained, append-only tier-run attestation ledger now answers the question "did this tier actually run?". The first execution of 8,799 previously-ungated CoSA tests found 4 real failures behind two years of assumed health. A bridge-contact guard and an import-discipline detector caught guards that fired without saying what to fix. This milestone's running rule: **a null is not evidence until the instrument is proven, and a green tier cannot vouch for an ungated twin**.
- **Model and data plumbing**. Mistral Small 3.2 24B stood up on GPU1 (vLLM pinned at 0.16.0, since 0.26.0 is CUDA-13-only and this driver can't run it). `DEEPILY_DATA_DIR` moved 449 runtime files out of the repo and out of `git clean -xdf`'s reach. An embedding-regeneration pipeline was built for all 578,364 logged texts with an adaptive GPU batch budget. It is gated, with zero live rows written.
- **The test suite roughly tripled**. 12,436 unit tests (from 3,549), 432 integration, 678 Playwright E2E, 724 TypeScript.

---

### What's New in v0.1.8 — the self-managing fleet, ready for the cloud

v0.1.8 turns the multi-session voice cockpit into a **self-coordinating engineering fleet** and prepares Lupin for GCP deployment:

- **Unified task-store + fleet liveness**. A single durable task store (`task_create` / `task_query` / `task_transition`) is now the one source of truth for owed work across every session. It is read by three consumers: the Stop-hook self-poke, the `:8001` fleet arbiter, and a human UI card. Sessions declare honored heartbeat *holds* so a parked worker is never falsely re-poked. The store-only cutover retired the legacy transcript mirror. Full design: `src/docs/fleet-liveness-and-task-store-architecture.md`.
- **Manager / worker fleet lifecycle**. Managers spawn worker crews into isolated git worktrees and drive a review queue (fresh-critical, reproduce-don't-trust). They merge reviewer-approved work held on the branch, and reap workers at steady state with continuity-preserving mementos and re-spin.
- **Notification-native AI↔AI messaging**. Peer sessions now DM each other over `dm_send` with the body delivered inline. That is ~18× cheaper than the retired commons-DM claim-check path, and a major step in the cosa-voice token-reduction endgame.
- **JavaScript → TypeScript multiplexer migration**. The notifications client is being ported to a typed, esbuild-bundled multiplexer behind a hard 100% c8 gate. The audio cluster (`SequentialAudioManager`, `TtsAudioCache`, `JobCompletionCache`), `lupin-nav`, and `websocket-diagnostic` were ported via a reusable standalone-entry pattern. Reconnect-parity and an auth-handshake-timeout watchdog were brought to legacy parity.
- **Bounded-CC agent migrations**. Podcast, Presentation, and Deep Research generators migrated from the firewalled Anthropic SDK to in-process bounded Claude Code (`sdk_query`). That shifted metered per-token spend onto already-paid Max-plan fixed cost.
- **Alembic migration integrity**. A true baseline migration (empty-DB `upgrade head` works without a stamp), and all-column NULL/NOT-NULL ORM-drift reconciliation. Hermetic create_all→upgrade-head idempotency regression tests guard the migration merge gate.
- **GCP cloud-test deployment validated**. Model server, OAuth-backed bounded CC, and a 17-table Cloud-SQL round-trip proven end-to-end via IAP tunnel; runbooks under `src/rnd/v0.1.8/2026.05.30-gcp-deployment/`.

---

### What's New in v0.1.7 — the multi-session voice cockpit

Lupin's voice loop grew from a single session into a **chorus of named AI collaborators working side by side**:

- **Per-session voice personas + chorus mode**. Every Claude Code session is allocated a distinct named voice (Mr. Radio, Rio, Tiberius, María, Krishna...). In chorus mode the voice *is* the disambiguator: you hear which session is speaking. Personas survive `/clear`, `/compact`, and resume, and an overflow pool covers more sessions than named slots. The new `request_persona` MCP tool lets a session reclaim its identity.
- **Inter-session commons**. Concurrent sessions now talk to each other. There is a shared blackboard (`commons_post` / `commons_read` / `commons_who`), direct messages (`commons_send_to`), and cross-session questions (`commons_ask_async` / `commons_ask_sync`). All of it is surfaced in a live Recent Activity stream and broadcast panel in the browser.
- **Manager-spawned headless reviewers**. One session can spin up N headless Claude Code reviewer sessions on demand (`spawn_sessions` / `dismiss_sessions` / `list_spawned_sessions`). This automates the cascaded plan-review workflow with idle-TTL reaping and manifest lineage.
- **Speakerphone mode (solo / chorus)**. The renamed, hardened successor to conversation mode, driven by a per-turn hook rider that adapts TTS brevity and interactive-tool routing to the live session state.
- **Notifications UI rebuilt in TypeScript**. The notifications surface was re-implemented as a typed, esbuild-bundled multiplexer. It sits behind a hard **100% c8 coverage gate** (lines + branches + functions), with a dedicated Jobs pane.
- **Multi-repo document viewer**. The in-browser doc viewer now serves whitelisted files from N registered repos via path-prefix routing, JWT-gated. It has a universal secrets blocklist and inline source-code + image rendering.
- **CJ Flow async multi-lane**. Long-running agentic jobs now run in a dedicated `ThreadPoolExecutor` pool with a ghost-job sweeper. A centralized `ApiResourceManager` does per-provider rate limiting, and a `GET /api/queue/pool-status` observability endpoint was added. Fast-lane sync agents are never blocked.
- **Bounded Claude Code = zero per-token cost**. Empirically confirmed on 12 May 2026: bounded `ClaudeCodeJob` work runs on Max-plan OAuth at zero metered cost. BFE and TFE migrated, with a documented cost model for choosing bounded-CC vs. firewalled SDK.
- **Heartbeat-poker**. A generic liveness / keep-alive abstraction for long-running jobs, riding the commons for cross-session check-ins.
- **100% coverage mandate, Lupin-wide**. Line + branch + function coverage is now a hard merge gate across the entire Lupin codebase.

Lupin is now a **multi-user platform preparing for GCP deployment**.
