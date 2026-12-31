---
name: agentic-voice-workflow
description: Build a voice-driven agentic process in Lupin, a queue job that reports its progress, asks the user questions on cards and speaks its result. Use when creating a new agent or background job, adding spoken messages or question cards to one, registering a job command, adding a way for a Claude session or a page to start a job, or reviewing any of these.
metadata:
  author: lupin-team
  version: "3.0"
  last-updated: "2026-12-31"
---

# Build a voice-driven agentic process

A voice-driven process is a queue job that reports its progress, asks questions on cards, and speaks its result.
It becomes available in two stages:

1. **Build it so that a Claude session starts it.** This skill covers that stage.
2. **Add it to the voice router.** Rick does this later, by his own decision, once the process works end to end. It is never part of the build. The steps are in `.claude/skills/agentic-voice-workflow/references/voice-routing.md`.

The skill holds decisions and pointers, and no templates. Copy from the real agents it names, because tests keep those working.

## 1. Decide before you write code

Write the answers on the task row. Each one changes the code.

| Question | Choices |
|---|---|
| **What goes in?** | One file, or a few short values. A session's request card takes exactly one file. |
| **What comes out?** | The files it leaves, where they go under `io/`, and the link the final card carries. |
| **How is it started?** | See section 2. |
| **What does it ask, and when?** | List every question. For each one, say what happens when nobody answers. See section 5. |
| **Who may start it, and who must answer?** | Two separate rules. Work that spends money or cannot be undone needs a ruling from Rick on both. |
| **Does it need a language model?** | If it does, use bounded Claude Code unless one of the five questions in `src/docs/cost-model-bounded-cc-vs-firewalled-sdk.md` says no. Record which one. |
| **Where can it be cancelled?** | Name the points between steps where stopping leaves nothing half done. |
| **How long can it run?** | Time the longest step. Name anything that goes stale while it runs, such as a claim on a folder, and renew it. The queue sets no time limit of its own. |
| **What survives a failure?** | Say which files stay, and whether a second run would pay for anything twice. |

## 2. Choose how a session starts it

| Way | Use it when | What you get |
|---|---|---|
| **Request card**, the `request_job` tool | The input is one file and the job needs no answers while it runs | Rick gets a yes/no card. The job runs under his login. |
| **Submit by name**, `POST /api/v2/submit` | The job asks questions while it runs, takes values instead of a file, or is being tested | The job runs under the login that submitted it. |
| **A click on a page** | The step spends money and must be a person's own act | A small router checks the login, then queues the job. `src/cosa/rest/routers/demo_videos.py` is the example. |

A process can use two of these: a card for a free preview, then a click for the step that costs money.

**Facts about the request card**

- By default, sixty seconds of silence counts as a yes. If a kind spends money or cannot be undone, set `silence_starts = False` on its `JobKind`. Then only a person's own yes starts it. `answer_seconds` sets how long the card stays open. The `host_run` kind does both. Never register such a kind without Rick's ruling on exactly that.
- The job runs with `interactive` off, so it must ask nothing. A question has three other places to go. The session can ask it first and write the answer into the file. It can be an option on the card. It can be asked afterwards, about the result.
- The file must be in a registered repo's main checkout. A file in a worktree is refused.
- The job is given a copy of the file, in a folder of its own. If it needs the original's place, for example to write back, name a command argument in the kind's `source_argument`. The job then receives the original's `<scope>/<path>` in that argument. Anything else it must know about the original has to be inside the file.
- A new kind needs one `JobKind` entry in `REGISTRY`, with a small function for the card's wording, and one `file_args` entry in the command's contract. The entry's shape is described where `file_args` is documented in `src/cosa/agents/runtime_argument_expeditor/expeditor.py`. Every option must also appear in that contract.
- The card checks that the file is readable text with an allowed extension. It does not know which types your job takes. A wrong type is refused by your builder, after the yes, so have the session check first. These checks and their messages are the podcast's, so a refusal can speak of a podcast.
- A refusal after the yes reaches nobody by itself. The card records the refusal, and the session has to call `job_request_status` to see it.
- Read `src/docs/wiki/capabilities/approved-job-door.md` and `src/docs/wiki/capabilities/approved-job-start.md` first.

**Facts about submitting by name**

- The body is `command`, `args`, and the queue settings `scheduled_at` and `monopolize` beside `args`, never inside it.
- A refused submit is HTTP 200 with `status: "failed"` and the reason in `error`. A queued one is `waiting`. A missing argument is `needs_input`. Read `status`, not the HTTP code. Check that `path` is `agent` too, because a mistyped command goes to the receptionist and can also answer `waiting`.
- Send `interactive: false` in `args` when nobody will be there to answer.
- `src/scripts/submit-test-suite.py` shows the login and the post. `read_reply` shows how to read the answer.
- The old per-agent submit addresses and `/api/push` answer 410. A new agent needs no address of its own.

## 3. Write the job

Read the first two, which are the newest and are small. Read the third if your job takes a file through the request card.

| Example | Copy it for |
|---|---|
| `src/cosa/agents/demo_narration/job.py` | The smallest whole job: one input folder, no model, one paid step, no payment made twice. Two things not to copy: it announces its own failures, and it looks for a cancel only once |
| `src/cosa/agents/demo_builder/job.py` | A job that asks questions, checks who answered, and calls bounded Claude Code |
| `src/cosa/agents/podcast_generator/job.py` | A file argument, a request-card kind, and the `interactive` flag. It is much larger, so copy only those parts |

A new agent is a folder in `src/cosa/agents/` with these files:

| File | Holds |
|---|---|
| `job.py` | A subclass of `AgenticJobBase` |
| `cosa_interface.py` | Its name as a sender, and the four message functions from `make_interface_functions`. About 25 lines. Start from `src/cosa/agents/demo_builder/cosa_interface.py`. For a yes/no question, also pass `ask_extras=( "priority", )`. For an open question, pass `feedback_extras=( "priority", )`. Without them, asking at `high` raises `TypeError`, and a question sent at the usual `medium` is silent |
| `config.py` | A dataclass of its settings, read by `load_dataclass_from_ini` |
| `client.py` | Only if it calls a model: a subclass of `BoundedCCClientBase` with the fewest tools it needs |

**The job class**

- Set `JOB_TYPE` and `JOB_PREFIX`. Supply `last_question_asked`, `do_all` and `_execute`. Set `self.cost_summary = None` in the constructor, or the owner's whole list of finished jobs fails to load. The full contract is `src/docs/wiki/capabilities/agentic-job-contract.md`.
- `do_all` is one line, unless the job can stall: return `_run_execute( … )`. It sets the state the queue reads, and it raises the error again. A job that catches its own failure and returns a sentence is filed as finished.
- `_run_execute` has no cancelled state. A job that stops early and returns a sentence is filed as completed, so the sentence must say it was cancelled and what was kept.
- Check `_cancel_requested` before each paid or slow step, and after each answer. Nothing else can stop the job.
- Run blocking work through `asyncio.to_thread`. To speak from inside it, keep the job's loop from `asyncio.get_running_loop()` in `_execute`. Then call `asyncio.run_coroutine_threadsafe( cosa_interface.notify_progress( … ), loop ).result()`. This works even when the thread runs a browser, and the message keeps the job's identity. A plain `ThreadPoolExecutor` loses track of whose job it is.
- Pass `lambda: self._cancel_requested` into blocking work that has several steps, so that it can stop between them. The demo builder does this. A cancel arrives through `POST /api/jobs/{job_id}/cancel`.
- Put the final note in `artifacts[ "abstract" ]`. The finished card shows it, and is blank without it. For the card's report button, set `artifacts[ "report_path" ]` relative to `io/`. `_io_view_link` makes a link for the note.
- Check a file argument yourself, with `resolve_within_root`. The request card checks its file, but a submit by name does not.
- Decide whether the job must outlive a server restart. Only the types in `AGENTIC_JOB_TYPES` are saved to the job history. Any other waiting job is lost on a restart, and can never be resumed. A job that was running when the server stopped is not run again, even when its type is in the list. `mark_interrupted_jobs` marks it interrupted. Only waiting jobs come back. The one exception is a job that only follows work running outside the server. Its type goes in `REATTACHABLE_JOB_TYPES`, and it is queued again with `reattached` set to True. `src/cosa/agents/host_run_follower/job.py` is the example. Add your `JOB_TYPE` to `AGENTIC_JOB_TYPES` if the job can be scheduled, waits in a queue, or stalls on a question.
- Decide what a refusal is. A job that ran and found its input wanting finishes, and its note says why. A job that could not do its work fails.
- Take stand-ins for the model client and any paid call as constructor arguments, so tests never reach the real ones.

**Settings**

- Every number and model name goes in `src/conf/lupin-app.ini`, with its explanation in `src/conf/lupin-app-splainer.ini`. Change both with the Edit tool, because a hook refuses scripts that write the first one.
- Name a model by its tier, such as `sonnet`. `resolve_model` turns the tier into the current model.

## 4. Speak

- **Say whose job it is, first.** Begin `_execute` with `self._set_chain_identity( cosa_interface )`. It sets the sender and the job's owner, for this job only. Without the owner, messages go to a default address. Your `cosa_interface.py` needs a `_get_sender_id` function, as the demo builder's has.
- **Pass `job_id=self.id_hash` on every message and question**, so it lands on this job's card.
- **Keep speech short.** At most three sentences, result first. No paths, ids or links. Those go in `abstract`.
- **Report each step that takes more than a few seconds.** In a loop, say "3 of 12". Over about 20 items, report every fifth.
- **Choose what is heard.** Only `high` and `urgent` are spoken. `low` and `medium` appear silently on the job's card. Send ordinary progress at `low`. Send a question at `high`, and progress only when it is worth interrupting him for.
- **Let the queue speak the ending.** It speaks the sentence `_execute` returns, at high priority and with your abstract. It speaks a failure as urgent, using only the first 100 characters of the error. Begin each error message with its cause. A job that also announces its ending at `high` is heard twice. A silent `low` card with the link is fine.
- **Make that sentence the outcome.** Say what was made and what was left out. "Done, but nothing was chosen" is a different message from "Done".

## 5. Ask

- **Silence is never consent.** Every question has a stated result when nobody answers. For a yes/no question the default is `"no"`.
- **Know how silence arrives.** When the user is offline, the server returns the default at once, as if it were an answer. So `ask_confirmation( default="yes" )` returns True with nobody there. With no default to return, or when the time runs out, `VoiceGateTimeoutError` is raised.
- **Know how a broken question arrives.** A yes/no question raises `VoiceGateUnreachableError`. An open question returns `None`, and a multiple-choice one returns empty answers. Treat all of these as no answer, never as a choice.
- **Check who answered when it matters.** The label is `human`, `default`, `not_operator` or `unattributed`, and `human` means Rick's own login. Before anything that spends money, publishes or deletes, accept only `human`.
- **Get that label the right way.** `ask_confirmation` returns only True or False, so it cannot tell a person's yes from a default. For a yes/no question that matters, add a small function to `cosa_interface.py` that calls `ask_confirmation_answer` on its dispatcher, and read `source`. Copy the shape of `edit_texts` in the demo builder's file. For a multiple-choice or open question, call `take_last_ask_answer_source` straight after the answer. `_check_answered_by_operator` in the demo builder shows the second form. It lets `unattributed` and a missing label through, so be stricter where money is involved.
- **Honour `interactive`.** When `self.interactive` is False, take the stated defaults and ask nothing. If no safe default exists, refuse in the builder function, before the job is queued. The base class stores the flag, but your code has to read it. `PodcastGeneratorJob` is the example.
- **Ask once, early and together.** One card with four questions beats four cards.
- **Lose no work to an unanswered card.** Save what exists, then end with a message that says where it is. Prefer this.
- **Stall only when the user must be able to resume.** It needs your own `do_all`, as in `src/cosa/agents/test_fix_expediter/job.py`, because `_run_execute` files every return as completed. It also needs `artifacts[ "checkpoint" ]` and your type in `AGENTIC_JOB_TYPES`. Read `src/docs/wiki/capabilities/tfe-state-and-checkpoint.md`. Resuming goes through `/api/v2/resume-job`, and the resumed job finds its saved state in `self._resume_checkpoint`.

The message functions and their failures are in `src/docs/wiki/capabilities/agent-voice-io.md`.

## 6. Register it

Every process needs the first five edits. The last three depend on what you built. The tests in section 7 catch a missing edit among the first six. Parts of the last two have no test, so check those by hand.

1. **The contract**: one entry in `JOB_ARG_CONTRACTS`. Each argument sits beside the question that asks for it. A question listed in `fallback_questions` can be asked even when the argument is optional, so list only what is worth asking.
2. **The builder**: a `_build_…` function in `src/cosa/rest/agentic_job_factory.py`, and its line in `_UNWRAPPED_JOB_BUILDERS`. Check the inputs and who is submitting here, and raise `ValueError` with a plain sentence. The caller receives that sentence. For a job only an admin may start, call `_require_admin_person` and pass your own `reason`, because the default one speaks of demo narration. The builder runs again when a restart restores a waiting job. It may refuse then too, for example because the input is gone: that job is marked failed, and the others are still restored. End with `_finish`, which stores the arguments and sets `interactive`.
3. **The voice exemption**: one entry in `INITIAL_DETECTION_EXEMPTIONS`, waiving `prompt`, `training` and `card`. Give the reason: started by a session, not yet offered by voice.
4. **The command list**: one line in `EXPECTED_COMMANDS`. It is kept by hand, so that no command appears without a person noticing.
5. **The test answers**: each new question's argument name in the `all_agents` profile of `TEST_PROFILES`.
6. **If it takes a file**: one line in `PROFILE_FOR_COMMAND`, naming the answer script that covers it. `all-agents.json` does if you wrote none. If your file ends in neither `.md` nor `.scenes.json`, also add a name with its ending to the fake folder listing in `src/tests/unit/test_file_arg_card_contract.py`.
7. **If it has a request card**: the `REGISTRY` entry from section 2. `src/tests/unit/test_approved_jobs_registry.py` lists the kinds and counts their options, so both change. Also add the kind and its options to the description of `request_job`, where a session reads them, and to `src/docs/wiki/capabilities/approved-job-door.md`.
8. **If it starts from a page**: copy `src/cosa/rest/routers/demo_videos.py`, which takes `require_admin` and queues with `flow.submit( …, speak=False )`. The command can still be submitted by name, so your builder must refuse the wrong person too. Four more places need the page:
   - the router's line in `src/lupin_app/main.py`
   - the page's entry in `src/cosa/rest/routers/pages.py`
   - the address in `src/docs/rest-api-reference/06-files-websockets-pages-push.md`
   - its browser test in one of the lists in `src/tests/e2e_ui/partition/`

Leave `_SPEAKABLE_AGENTIC`, `_USER_INITIABLE_AGENTIC`, the router prompt and the training files alone.

## 7. Test it

You own the tests. Never hand a check to Rick that a test could make.

| Level | Must prove | Where |
|---|---|---|
| **Unit** | Success. Failure ends in the failed state. The finished job appears in the owner's lists, as in `src/tests/unit/test_demo_narration_done_card.py`. Cancel at every point. Each question answered, refused, timed out and answered by default. `interactive` off asks nothing. Nothing is paid for twice. | On the host, with fakes. `src/tests/unit/test_demo_builder_job.py` is the example |
| **Registration** | The edits in section 6 agree | `src/tests/unit/test_v2_registry_drift_guard.py`, `src/tests/unit/test_v2_agents_endpoint.py`, `src/tests/unit/test_notification_proxy.py`, `src/tests/unit/test_file_arg_card_contract.py`, `src/tests/unit/test_approved_jobs_registry.py`, `src/tests/unit/test_agentic_disambiguation.py` |
| **Live** | A real submit runs on the queue and ends in the right list | Port 8000, scheduled. `src/tests/integration/test_demo_narration_live.py` is the example |
| **Browser** | Every page or card you added works when clicked | `src/tests/e2e_ui/` |
| **End to end** | A Claude session starts it the way section 2 says, and the real output is right | Once, before you call it done. Put the job id on the row |

- A new worktree has no packages. Link `.venv` and `node_modules` from the main checkout first, or tests fail for that reason alone.
- Port 8000 is for anything that changes stored state. The rules are in `src/docs/doctrine/testing-venues.md`. Never use `curl`.
- The notification proxy can answer cards in a live test. Its answers do not count as Rick's, so a job that requires Rick's own answer refuses them. Cover that path with fakes.
- During a suite on port 8000, the queue holds back every job that is not the suite's own child. Submit through `lineage_request`, as the live example does, or your job waits until the suite ends.
- A server runs the code it started with. After a merge, restart it before testing live, and only when nothing is running.

## 8. Before review

- 100% coverage of lines, branches and functions. `src/tests/run-coverage-gate.sh` checks it.
- Docstrings follow `src/docs/docstring-standard.md`.
- Wiki pages pin the functions they describe. If you changed one, `PYTHONPATH=src python -m cosa.repo.symindex lint` lists the pages that are now out of date, including pages about other jobs.
- `src/tests/run-census-guards.sh` passes. It takes about ten minutes on a busy machine. It reads the files git knows, so `git add` yours first.
- `src/tests/run-doclint-gate.sh` passes. A new folder in `src/cosa/agents/` needs its row in `src/docs/doc-metrics-dashboard.md`.
- A reuse check on every new function, as `.claude/skills/reuse-reviewer/SKILL.md` describes. The gate wants a `SEARCHED` line for every shortlisted candidate of every ruling, so expect several hundred lines for a large job. Definitions can share one receipt. The line formats are in section 4 of planning-is-prompting `workflow/plan-review.md`.
- A capability page in `src/docs/wiki/capabilities/`, with its line in `src/docs/wiki/INDEX.md`. `src/docs/wiki/capabilities/demo-builder.md` is the example.
- A reviewer's verdict. The reviewer reads sections 4 and 5 against every message and every question.

## Keep this skill true

`src/tests/unit/test_agentic_voice_workflow_skill.py` fails in three cases:

- a path cited here is missing
- a name or value is gone from the file that `.claude/skills/agentic-voice-workflow/references/names.md` gives for it
- the skill uses a code name that the list lacks

If it fails because you renamed something, correct the skill in the same commit.
