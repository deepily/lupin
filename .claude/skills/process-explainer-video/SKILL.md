---
name: process-explainer-video
description: Turn a process explainer into a short animated video. Reads an existing explainer, or interviews the user about a topic, or applies the notes Rick sent from the preview viewer. Drafts the scene file and words, shows a still per scene, and submits a preview run. Use when asked to make, redo or fix a process explainer video, an animated explainer, or the chart of one.
metadata:
  author: lupin-team
  version: "1.0"
  last-updated: "2026-12-21"
---

# Process explainer video

You make a scene file, and Lupin turns it into a preview video. A scene file is one JSON file beside the explainer. It holds the chart, the words and one exact quote per scene. Its rules are in `src/docs/wiki/capabilities/process-explainer.md`.

Nothing is spoken until Rick clicks Narrate in the preview viewer. A preview buys no speech, so you may submit one without asking.

## Rules for every path

- **Write in the main checkout.** The explainer and its scene file belong to a repo. Write them in that repo's main checkout, never in a worktree. The server cannot see a worktree, and `request_job` refuses a file in one.
- **Never change the explainer.** Read it. If a sentence in it is wrong or unclear, tell Rick and stop there.
- **Every quote is exact.** Each scene's `quote` must be in the explainer, character for character. The check refuses a wrapped line or a curly quote mark.
- **Every line must be in the explainer.** A line may reword or shorten it, or point at the chart. It may not add a fact, a number, a name, a cause or an order the explainer does not give.
- **Agree the misreadings first.** Ask what a viewer could wrongly take away, and list each as a sentence in `misreadings`. The judge refuses a line that invites one.
- **Use the word budget.** Run `python -m cosa.agents.process_explainer.host_command budget "<length>"` and write no more words than it prints. When the command cannot read the length, say the length you understood in seconds and ask Rick to confirm it.
- **Only the motions the chart needs.** Use `build` to add boxes, `trace` to follow a route, and `morph` only when there are two states.
- **Show a still per scene, and change them until Rick says yes.** Then submit.

## Check and show

Run this from the Lupin main checkout, with `LUPIN_ROOT` and `PYTHONPATH` pinned to it:

```bash
python -m cosa.agents.process_explainer.host_command check <path to the scene file>
```

It draws a PNG still per scene into `io/process-explainer/<name>-<hash>/`, runs the quote check and the judge, and prints each result. It exits 1 when one fails. Show Rick the stills with a doc viewer link for each, and fix the scene file until every result is a pass.

A result of "could not check" is not a pass. Read its cause. A run with that result is never submitted, and lines are never reworded to get around it.

## Commit

Commit the scene file and nothing else, in the repo it is in:

```bash
git -C <repo> commit -F <message file> -- <the scene file's path>
```

Name the branch the repo is on. Never add another file, never push, and say which commit you made.

## Submit

Call `request_job( kind="process_explainer", path=<absolute path of the scene file in the main checkout> )`. Add `options={ "answers": <run id> }` only when the preview answers a run's notes. Rick gets a yes/no card, and the job starts on his yes or after a minute of silence. Read the card with `job_request_status( card_id )`. Tell Rick the card id and the run's link when the job has started.

## From an existing explainer

1. Read the explainer, and leave it as it is.
2. Propose, in a few lines, the one example the video will follow, and what it leaves out. Wait for Rick's answer.
3. Agree the misreadings and the length.
4. Draft the scene file: the elements and their places, the arrows, the scenes with their quotes and lines, and the cards' words.
5. Check and show, then commit, then submit.

## From a topic

The topic has no explainer yet, so the skill writes one first.

1. Hand the questions to the `interactive-requirements-elicitation` skill. Ask who the viewer is and what they should be able to say afterwards. Ask for the one example to follow, what to leave out, and what a viewer could wrongly take away.
2. Write the explainer as a short Markdown file in the main checkout of the repo Rick names. Keep to what was agreed, and state every fact the video will use in plain sentences. The quotes and the judge are measured against this file.
3. Show Rick the explainer and wait for his yes. The video can only say what it says.
4. Then follow the path for an existing explainer from the third step.
5. Commit the explainer and the scene file as two commits, each holding its own file. The video cannot be better than its explainer, and a person may want to fix one and not the other.

## From notes sent in the viewer

Not written yet.
