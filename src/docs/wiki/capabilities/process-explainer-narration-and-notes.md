---
capability: process-explainer-narration-and-notes
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.process_explainer.narrate.copy_back_note@6e1e72ed0e
  - cosa.agents.process_explainer.narrate.make_compose@db803757e5
  - cosa.agents.process_explainer.narrate.spoken_text@b33a942207
  - cosa.agents.process_explainer.notes.NotesRefused@c63b415dc9
  - cosa.agents.process_explainer.notes.claude_is_working@b2461144c8
  - cosa.agents.process_explainer.notes.is_unanswered@4347ce13d3
  - cosa.agents.process_explainer.notes.main@a2d1e794cf
  - cosa.agents.process_explainer.notes.mark_answered@6301274a71
  - cosa.agents.process_explainer.notes.read_notes@72519171a8
  - cosa.agents.process_explainer.notes.save_notes@105e453e59
  - cosa.agents.process_explainer.notes.touch_waiting@d6469c85c4
  - cosa.agents.process_explainer.notes.wait_for_notes@00263d94dd
---
# Process explainer: narration and chart notes
What runs after a preview: narrating it, or sending notes about its charts. Both start on [[process-explainer-viewer]].

## Narration (`narrate.py`)
- `make_compose( job, directory )` builds the function the demo narration job runs ([[demo-video-gallery-and-narration]]). It checks the run again and buys nothing if it may not be narrated.
- It renews the claim after the checks, each sentence, the drawing and the joining. Progress updates one line in place for voicing and one for drawing. Each step is also written to `run.json` as `progress`, in the same words, and cleared at the end. `note_job_ended` clears a wait left by a job that ended before it voiced anything.
- `spoken_text` gives the words from the scene copy through `list_sentences`, so a hand-edited `narration.txt` changes nothing.
- `copy_back_note` names the copy-back command on the finished card when edited words are not copied back.

## Chart notes (`notes.py`)
- `save_notes` writes `notes.json`, one trimmed text per scene, and any sentences to add to the document (`add_to_document`). It raises `NotesRefused` for an unknown scene, all-empty notes with nothing to add, or notes already answered.
- `save_additions` keeps sentences asked into the document without a note in `additions.json`. `read_chart_notes` ignores a `notes.json` that holds only such sentences, so they never block Narrate.
- `read_notes` returns the notes or `None`. `is_unanswered` says whether no new run has answered them.
- `mark_answered` writes the answering run's id, under the folder's lock.
- `wait_for_notes` polls for notes, calling `touch_waiting` before each look. `main` is that waiting command: it exits 0 with notes, 1 with none, 2 without a folder.
- `claude_is_working` is true when the waiting file was refreshed within the freshness window.

## Don't
- Don't send notes and expect to narrate that run. A new preview run answers them.
