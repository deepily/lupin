---
capability: demo-builder-folder-and-script-card
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.demo_builder.cosa_interface.edit_texts@a25a16bfa6
  - cosa.agents.demo_builder.folder.checked_release@5fc4f017c6
  - cosa.agents.demo_builder.folder.make_demo_folder@d355c20969
  - cosa.agents.demo_builder.job.DemoBuilderJob@48b920c943
  - cosa.agents.demo_builder.scenes.build_scene_list@28708c4ac2
  - cosa.agents.demo_builder.scenes.write_scene_list@fd0da84b9c
  - cosa.agents.demo_builder.script_card.build_script_card@01f841a792
  - cosa.agents.demo_builder.script_card.left_out_notes@ed0e61cc26
  - cosa.agents.demo_builder.script_card.read_script_answers@a9bb1b9edb
  - cosa.agents.demo_builder.script_card.record_demo@ab69fd7772
  - cosa.agents.demo_builder.script_card.save_lines@bc828a57e3
---
# Demo builder: the folder, the scenes and the script card
The second half of [[demo-builder]]. It covers where a demo lives and the card shown before recording.

## The job and the folder
- `DemoBuilderJob` runs the whole job in the agentic pool.
- `checked_release` returns the release folder a new demo goes under. It takes the `release` argument, else `demo video release`, and refuses a bad one.
- `make_demo_folder` creates the folder for a new demo.

## The scenes
- `build_scene_list` builds the scene list from the understanding, the answers and the rounds.
- `write_scene_list` saves it as `scenes.json` beside the demo.

## The script card
- `edit_texts` shows one card of text boxes through the dispatcher.
- `build_script_card` builds the card shown before recording.
- `left_out_notes` names each scene left out and each step refused, one line each.
- `read_script_answers` reads the answers against the lines and the character limit.
- `save_lines` writes the approved talk track to `narration.txt`. Silent lines are left out.
- `record_demo` replays the approved script and puts the silent video in the demo's folder.
