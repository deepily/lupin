---
name: process-explainer-video
description: Turn a process explainer into a short animated video. Reads an existing explainer, or interviews the user about a topic, or applies the notes Rick sent from the preview viewer. Drafts the scene file and words, shows a still per scene, and submits a preview run. Use when asked to make, redo or fix a process explainer video, an animated explainer, or the chart of one.
metadata:
  author: lupin-team
  version: "1.3"
  last-updated: "2027-01-01"
---

# Process explainer video

You make a scene file, and Lupin turns it into a preview video. A scene file is one JSON file beside the explainer. It holds the chart, the words and one exact quote per scene. Its rules are in `src/docs/wiki/capabilities/process-explainer.md`.

Nothing is spoken until Rick clicks Narrate in the preview viewer. A preview buys no speech, so you may submit one without asking.

## Rules for every path

- **Write in the main checkout.** The explainer and its scene file belong to a repo. Write them in that repo's main checkout, never in a worktree. The server cannot see a worktree, and `request_job` refuses a file in one.
- **Never write `written_by` or `key_point_by`.** They mark words Rick typed in the viewer, and only the server writes them. When you change such a sentence or key point, remove its mark.
- **Never change the explainer.** Read it. If a sentence in it is wrong or unclear, tell Rick and stop there. The one exception is a sentence Rick asked to add from the viewer, once Rick has approved your wording.
- **Every quote is exact.** Each scene's `quote` must be in the explainer, character for character. The check refuses a wrapped line or a curly quote mark.
- **Every line must be in the explainer.** A line may reword or shorten it, or point at the chart. It may not add a fact, a number, a name, a cause or an order the explainer does not give.
- **Agree the misreadings first.** Ask what a viewer could wrongly take away, and list each as a sentence in `misreadings`. The judge refuses a line that invites one.
- **A new video has two voices: Maria asks, Mr. Radio answers.** This is Rick's ruling. Give each of Maria's lines `"speaker": "Maria"`, about one line in four. A line with no `speaker` is Mr. Radio's. Leave the file's own `speaker` field out, and keep names out of `text`.
- **Maria's question adds no fact.** It asks what the next line answers, from what the explainer says.
- **One narrator only when Rick asks.** When his request names one, write that name in the file's `speaker` field and no `speaker` on any line. Never change the speakers of a file that already has its words, unless Rick asks.
- **Say what you leave out, and point to it.** This is Rick's rule. A video may leave a concept out to keep the story simple or to save time. It then says so, and names or links a drill-down video for that concept. File a ticket for that video with `task_create`. The line that says so must be in the explainer, like every other line. If the explainer does not say it, tell Rick.
- **Every video opens with a topic sentence.** Write `title_card.topic`, one sentence Mr. Radio says, such as "Today we're talking about why a snooze is not a delete." The two greetings before it are fixed, so write none. The judge does not read the topic sentence or the cards, so hold them to the explainer yourself.
- **Every scene ends in a pause.** It is one second unless the scene says otherwise. Write `pause`, 0 to 10 seconds, on a scene only when it needs another. A chart that takes time to read may need a longer one.
- **Add a key point where it helps.** A key point is the one line to keep from a scene. It shows during the pause. Write `key_point`, at most 60 characters, and only on the scenes that have such a line. Set `key_point_page` to true when it should fill the screen. It must be in the explainer, and the judge reads it like a spoken line.
- **Use the word budget.** Run `python -m cosa.agents.process_explainer.host_command budget "<length>" --scenes <number of scenes>` and write no more words than it prints. It counts for the two voices. When Rick named one narrator, add `--speaker "<name>"`, because the voices talk at different speeds. When the command cannot read the length, say the length you understood in seconds and ask Rick to confirm it.
- **Only the motions the chart needs.** Use `build` to add boxes, `trace` to follow a route, and `morph` only when there are two states.
- **Show a still per scene, and change them until Rick says yes.** Then submit.

## Check and show

Run this from the Lupin main checkout, with `LUPIN_ROOT` and `PYTHONPATH` pinned to it:

```bash
python -m cosa.agents.process_explainer.host_command check <path to the scene file>
```

It draws a PNG still per scene into `io/process-explainer/<name>-<hash>/`, runs the quote check and the judge, and prints each result. It exits 1 when one fails. Show Rick the stills with a doc viewer link for each, and fix the scene file until every result is a pass or `advice`.

`advice` is a doubt about words Rick typed in the viewer. It stops nothing. Tell Rick the reason, and do not change the words yourself.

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
4. Draft the scene file: the elements and their places, the arrows, and the scenes with their quotes and lines. Give it the title card with its topic sentence, Maria's questions, the closing card, and any pause or key point.
5. Check and show, then commit, then submit.

## From a topic

The topic has no explainer yet, so the skill writes one first.

1. Hand the questions to the `interactive-requirements-elicitation` skill. Ask who the viewer is and what they should be able to say afterwards. Ask for the one example to follow, what to leave out, and what a viewer could wrongly take away.
2. Write the explainer as a short Markdown file in the main checkout of the repo Rick names. Keep to what was agreed, and state every fact the video will use in plain sentences. The quotes and the judge are measured against this file.
3. Show Rick the explainer and wait for his yes. The video can only say what it says.
4. Then follow the path for an existing explainer from the third step.
5. Commit the explainer and the scene file as two commits, each holding its own file. The video cannot be better than its explainer, and a person may want to fix one and not the other.

## From notes sent in the viewer

In the preview viewer Rick can change the words, the speakers, the topic sentence, the pauses and the key points. He can add, move and remove sentences, and reorder and drop scenes. Edits start a new preview without you. He can also write one note per scene about its chart, and those come to you; only a note holds the preview back. A Submit that leaves something for you sends a direct message with the run's id. It goes to the seat of the INI key `process explainer pickup persona`. You start from the run's id, which is the `id` in the viewer's link, `/app/explainers/preview?id=<run id>`. The run's folder is `io/demo-videos/<release>/<run id>/` in the Lupin main checkout.

1. **Wait for the notes.** Start this as a background command: `python -m cosa.agents.process_explainer.notes <run folder>`. While it runs, the viewer tells Rick that Claude is working on his notes. It prints each scene's note once there are any. It waits up to four hours. When the session was started again later, read `notes.json` in the run folder instead. Notes count only while its `answered_by` is empty.
2. **Copy the edited words back first.** Run `python -m cosa.agents.process_explainer.host_command copy-back <run id>` before changing anything else. It copies the run's scene file over the one beside the explainer. It refuses while a run holds the folder, so wait and try again. It refuses when the file changed since the run started, so tell Rick and stop there. Commit that file alone, as in the Commit section, so an edit made in the viewer is never lost to a chart change.
3. **Change the chart each note is about.** Edit the scene file beside the explainer. Change only what the note asks for, and keep the words, the order and the settings as Rick left them. Quotes stay exact, and a changed word stays inside the explainer's facts.
4. **Check and show.** Run the check as above and show a new still for every scene a note named. Change them until Rick says yes.
5. **Commit and submit.** Commit the scene file alone. Submit with `options={ "answers": "<run id>" }`. The old run's viewer then links to the new preview, and offers Narrate on it.

**Add to the document.** Sentences Rick ticked with no note are in `additions.json` in the run folder. The new preview has already started. With a note they are in `notes.json`, and the waiting command prints each as `add to the document, <scene>: <sentence>`. Draft one plain line for the explainer and ask Rick to approve it on a card. Add only the approved line, and commit the explainer alone.

A note that is unclear gets one question back to Rick, in the session. Some notes ask for what the scene file cannot say, such as how thick an arrow is. Answer with the nearest thing it can say, such as a label. Say so in the commit message. The viewer locks its note boxes after Submit sends a note, so Rick cannot fix a wrong note there. Rick can also send a note with no edited words, or edit words with no note. Do the steps that apply and skip the others.
