---
name: agentic-voice-workflow
description: Build a voice-driven agentic process in Lupin, a queue job that speaks its progress, asks the user questions on cards and reports its result. Use when creating a new agent or background job, adding spoken messages or question cards to one, registering a job command, letting a Claude session start a job, or reviewing any of these.
metadata:
  author: lupin-team
  version: "3.0"
  last-updated: "2026-12-17"
---

# Build a voice-driven agentic process

A voice-driven process is a queue job that speaks its progress, asks questions on cards, and reports its result.
It becomes available in two stages:

1. **Build it so that a Claude session starts it.** This skill covers that stage.
2. **Add it to the voice router.** Rick does this later, by his own decision, once the process works end to end. It is never part of the build. See "Later: voice routing".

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
| **What survives a failure?** | Say which files stay, and whether a second run would pay for anything twice. |

## 2. Choose how a session starts it

| Way | Use it when | What you get |
|---|---|---|
| **Request card**, the `request_job` tool | The input is one file and the job needs no answers while it runs | Rick gets a yes/no card. The job runs under his login. |
| **Submit by name**, `POST /api/v2/submit` | The job asks questions while it runs, takes values instead of a file, or is being tested | The job runs under the login that submitted it. |
| **A click on a page** | The step spends money and must be a person's own act | A small router checks the login, then queues the job. `src/cosa/rest/routers/demo_videos.py` is the example. |

A process can use two of these: a card for a free preview, then a click for the step that costs money.

**Facts about the request card**

- Sixty seconds of silence counts as a yes. Never register a kind that spends money, or cannot be undone, without Rick's ruling on exactly that.
- The job runs with `interactive` off, so it must ask nothing. Put the questions before the card, where the session asks them and writes the answers into the file. Or put them after the run, on the result.
- The file must be in a registered repo's main checkout. A file in a worktree is refused.
- A new kind needs one `JobKind` entry in `REGISTRY`, and one `file_args` entry in the command's contract. Every option must also appear in that contract.
- Read `src/docs/wiki/capabilities/approved-job-door.md` and `src/docs/wiki/capabilities/approved-job-start.md` first.

**Facts about submitting by name**

- The body is `command`, `args`, and the queue settings `scheduled_at` and `monopolize` beside `args`, never inside it.
- A refused submit is HTTP 200 with `status: "failed"` and the reason in `error`. A queued one is `waiting`. A missing argument is `needs_input`. Read `status`, not the HTTP code.
- Send `interactive: false` in `args` when nobody will be there to answer.
- `src/scripts/submit-test-suite.py` shows the login and the post. `read_reply` shows how to read the answer.
- The old per-agent submit addresses and `/api/push` answer 410. A new agent needs no address of its own.

## 3. Write the job

Read these two first. They are the newest, and they are small.

| Example | Copy it for |
|---|---|
| `src/cosa/agents/demo_narration/job.py` | The smallest whole job: one input folder, no model, one paid step, no payment made twice |
| `src/cosa/agents/demo_builder/job.py` | A job that asks questions, checks who answered, and calls bounded Claude Code |

A new agent is a folder in `src/cosa/agents/` with these files:

| File | Holds |
|---|---|
| `job.py` | A subclass of `AgenticJobBase` |
| `cosa_interface.py` | Its name as a sender, and the four message functions from `make_interface_functions`. About 25 lines. Copy `src/cosa/agents/demo_builder/cosa_interface.py` |
| `config.py` | A dataclass of its settings, read by `load_dataclass_from_ini` |
| `client.py` | Only if it calls a model: a subclass of `BoundedCCClientBase` with the fewest tools it needs |

**The job class**

- Set `JOB_TYPE` and `JOB_PREFIX`. Supply `last_question_asked`, `do_all` and `_execute`. The full contract is `src/docs/wiki/capabilities/agentic-job-contract.md`.
- `do_all` is one line: return `_run_execute( … )`. It sets the state the queue reads, and it raises the error again. A job that catches its own failure and returns a sentence is filed as finished.
- `_run_execute` has no cancelled state. A job that stops early and returns a sentence is filed as completed, so the sentence must say it was cancelled and what was kept.
- Check `_cancel_requested` before each paid or slow step, and after each answer. Nothing else can stop the job.
- Run blocking work through `asyncio.to_thread`.
- Put the final note in `artifacts[ "abstract" ]`. The finished card shows it, and is blank without it.
- Take stand-ins for the model client and any paid call as constructor arguments, so tests never reach the real ones.

**Settings**

- Every number and model name goes in `src/conf/lupin-app.ini`, with its explanation in `src/conf/lupin-app-splainer.ini`.
- Name a model by its tier, such as `sonnet`. `resolve_model` turns the tier into the current model.

## 4. Speak

- **Set who is speaking for each job.** Call `set_dispatch_context` at the start of `_execute`, with a sender id built from `base_id`. Several jobs run at once and share the module's variables, so a job that only sets `SENDER_ID` can speak under another job's name.
- **Pass `job_id=self.id_hash` on every message and question**, so it lands on this job's card.
- **Keep speech short.** At most three sentences, result first. No paths, ids or links. Those go in `abstract`.
- **Say something at each step that takes more than a few seconds.** In a loop, say "3 of 12". Over about 20 items, speak every fifth.
- **Match the priority to the news.** Progress is `low`, a result worth hearing is `medium`, a question or a failure is `high`.
- **End with the outcome.** Say what was made, what was left out, and link the file. "Done, but nothing was chosen" is a different message from "Done".

## 5. Ask

- **Silence is never consent.** Every question has a stated result when nobody answers. For a yes/no question the default is `"no"`.
- **Know how silence arrives.** When the user is offline, the server returns the default at once, as if it were an answer. So `ask_confirmation( default="yes" )` returns True with nobody there. When the time runs out, `VoiceGateTimeoutError` is raised instead. Handle both.
- **Check who answered when it matters.** `take_last_ask_answer_source`, or `source` on a `ConfirmationAnswer`, says `human`, `default`, `not_operator` or `unattributed`. `human` means Rick's own login. Refuse `default` and `not_operator` before anything that spends money, publishes or deletes. `_check_answered_by_operator` in the demo builder is the example.
- **Honour `interactive`.** When `self.interactive` is False, take the stated defaults and ask nothing. If no safe default exists, refuse in the builder function, before the job is queued. The base class stores the flag, but your code has to read it. `PodcastGeneratorJob` is the example.
- **Ask once, early and together.** One card with four questions beats four cards.
- **Lose no work to an unanswered card.** Save what exists, then either end with a message that says where it is, or stall and resume. `src/docs/wiki/capabilities/tfe-state-and-checkpoint.md` covers stalling. Resuming goes through `/api/v2/resume-job`.

The message functions and their failures are in `src/docs/wiki/capabilities/agent-voice-io.md`.

## 6. Register it

Five edits. Tests fail if one is missing.

1. **The contract**: one entry in `JOB_ARG_CONTRACTS`. Each argument sits beside the question that asks for it. A question listed in `fallback_questions` can be asked even when the argument is optional, so list only what is worth asking.
2. **The builder**: a `_build_…` function in `src/cosa/rest/agentic_job_factory.py`, and its line in `_UNWRAPPED_JOB_BUILDERS`. Check the inputs and who is submitting here, and raise `ValueError` with a plain sentence. The caller receives that sentence. End with `_finish`, which stores the arguments and sets `interactive`.
3. **The voice exemption**: one entry in `INITIAL_DETECTION_EXEMPTIONS`, waiving `prompt`, `training` and `card`. Give the reason: started by a session, not yet offered by voice.
4. **The command list**: one line in `EXPECTED_COMMANDS`. It is kept by hand, so that no command appears without a person noticing.
5. **The test answers**: each new question's argument name in the `all_agents` profile of `TEST_PROFILES`.

For a request card, also add the `REGISTRY` entry from section 2. `src/tests/unit/test_approved_jobs_registry.py` lists the kinds and needs the new one.

Leave `_SPEAKABLE_AGENTIC`, `_USER_INITIABLE_AGENTIC`, the router prompt and the training files alone.

## 7. Test it

You own the tests. Never hand a check to Rick that a test could make.

| Level | Must prove | Where |
|---|---|---|
| **Unit** | Success. Failure ends in the failed state. Cancel at every point. Each question answered, refused, timed out and answered by default. `interactive` off asks nothing. Nothing is paid for twice. | On the host, with fakes. `src/tests/unit/test_demo_builder_job.py` is the example |
| **Registration** | The five edits agree | `src/tests/unit/test_v2_registry_drift_guard.py`, `src/tests/unit/test_v2_agents_endpoint.py`, `src/tests/unit/test_notification_proxy.py` |
| **Live** | A real submit runs on the queue and ends in the right list | Port 8000, scheduled. `src/tests/integration/test_demo_narration_live.py` is the example |
| **Browser** | Every page or card you added works when clicked | `src/tests/e2e_ui/` |
| **End to end** | A Claude session starts it the way section 2 says, and the real output is right | Once, before you call it done. Put the job id on the row |

- Port 8000 is for anything that changes stored state. The rules are in `src/docs/doctrine/testing-venues.md`. Never use `curl`.
- The notification proxy can answer cards in a live test. Its answers do not count as Rick's, so a job that requires Rick's own answer refuses them. Cover that path with fakes.
- A server runs the code it started with. After a merge, restart it before testing live, and only when nothing is running.

## 8. Before review

- 100% coverage of lines, branches and functions.
- Docstrings follow `src/docs/docstring-standard.md`.
- `src/tests/run-census-guards.sh` passes.
- A reuse check on every new function, as `.claude/skills/reuse-reviewer/SKILL.md` describes.
- A capability page in `src/docs/wiki/capabilities/`, with its line in `src/docs/wiki/INDEX.md`. `src/docs/wiki/capabilities/demo-builder.md` is the example.
- A reviewer's verdict. The reviewer reads sections 4 and 5 against every message and every question.

## Later: voice routing

Only when Rick asks, and only after the end-to-end run in section 7 has passed:

1. Add the command to `_SPEAKABLE_AGENTIC`, and to `_USER_INITIABLE_AGENTIC` if a person may also pick it from the list.
2. Add its description to `_AGENTIC_DESCRIPTIONS`, and its name to `CARD_LABELS`.
3. Remove its entry from `INITIAL_DETECTION_EXEMPTIONS`.
4. Rebuild the router prompt with `PYTHONPATH=src python -m cosa.rest.v2.router_prompt_generator`. Never edit that file by hand. The command can be spoken from this point.
5. Add its example phrases to `src/conf/training/agent-router-agentic-commands.json`. Training on them is a separate step, and Rick starts it.

## Names this skill relies on

`src/tests/unit/test_agentic_voice_workflow_skill.py` fails in three cases:

- a path in this skill is missing
- a name or value below is gone from its file
- the skill uses a code name that this table lacks

If it fails because you renamed something, correct the skill in the same commit.

| File | Names | Values |
|---|---|---|
| `src/cosa/agents/agentic_job_base.py` | `AgenticJobBase`, `JOB_TYPE`, `JOB_PREFIX`, `last_question_asked`, `do_all`, `_execute`, `_run_execute`, `_cancel_requested`, `base_id`, `interactive`, `id_hash`, `artifacts` |  |
| `src/cosa/agents/utils/agent_notification_dispatcher.py` | `make_interface_functions`, `set_dispatch_context`, `take_last_ask_answer_source`, `ask_confirmation`, `ConfirmationAnswer`, `source` | `human`, `default`, `not_operator`, `unattributed` |
| `src/cosa/agents/demo_builder/cosa_interface.py` | `SENDER_ID` |  |
| `src/cosa/agents/demo_builder/job.py` | `_check_answered_by_operator` |  |
| `src/cosa/agents/podcast_generator/job.py` | `PodcastGeneratorJob` |  |
| `src/cosa/agents/test_fix_expediter/state.py` | `VoiceGateTimeoutError` |  |
| `src/cosa/agents/shared/config_loader.py` | `load_dataclass_from_ini` |  |
| `src/cosa/agents/shared/bounded_cc_client.py` | `BoundedCCClientBase` |  |
| `src/cosa/utils/model_spec.py` | `resolve_model` |  |
| `src/cosa/agents/runtime_argument_expeditor/agent_registry.py` | `JOB_ARG_CONTRACTS` |  |
| `src/cosa/agents/runtime_argument_expeditor/expeditor.py` | `fallback_questions`, `file_args` |  |
| `src/cosa/agents/notification_proxy/config.py` | `TEST_PROFILES` | `all_agents` |
| `src/cosa/agents/test_suite/v2_client.py` | `read_reply` | `waiting` |
| `src/cosa/rest/agentic_job_factory.py` | `_UNWRAPPED_JOB_BUILDERS`, `_finish` |  |
| `src/cosa/rest/approved_jobs.py` | `JobKind`, `REGISTRY` |  |
| `src/cosa/rest/routers/v2_ask.py` | `command`, `args`, `scheduled_at`, `monopolize`, `status`, `error` |  |
| `src/cosa/rest/todo_fifo_queue.py` | `CARD_LABELS` |  |
| `src/cosa/rest/v2/flow.py` |  | `needs_input`, `failed` |
| `src/cosa/rest/v2/registry.py` | `_SPEAKABLE_AGENTIC`, `_USER_INITIABLE_AGENTIC`, `_AGENTIC_DESCRIPTIONS` |  |
| `src/lupin_mcp/cosa_voice_mcp.py` | `request_job` |  |
| `src/tests/unit/test_v2_agents_endpoint.py` | `EXPECTED_COMMANDS` |  |
| `src/tests/unit/test_v2_registry_drift_guard.py` | `INITIAL_DETECTION_EXEMPTIONS` |  |
