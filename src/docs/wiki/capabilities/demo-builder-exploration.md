---
capability: demo-builder-exploration
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.demo_builder.explore.build_script@fe5a4c3163
  - cosa.agents.demo_builder.explore.explore_demo@8360ceec06
  - cosa.agents.demo_builder.explore.explore_scene@0382457204
  - cosa.agents.demo_builder.explore.make_replay@5256cb4c7d
  - cosa.agents.demo_builder.explore.narrated_seconds@db71acb8cb
  - cosa.agents.demo_builder.explore.read_scene@9ca94ad230
  - cosa.agents.demo_builder.explore.run_replay@f1c1410fb5
  - cosa.agents.demo_builder.explore.write_demo@7c622ba6c2
  - cosa.agents.demo_builder.explore.write_frame@5f7ffa5c8f
---
# Demo builder: trying the scenes out

After the clarification card, the job turns the scene list into a demo script that has really run. `build_script` (`src/cosa/agents/demo_builder/explore.py`) does it. No speech is bought.

## Who does what
The model proposes; the job drives the browser. The model keeps its read-only tools and never sees the login. The plan had the model drive the browser through Bash and called that an engineering choice.

1. `write_frame` asks for the title, the closing card and one sentence over each.
2. `explore_scene` asks for one scene as JSON: 2 to 12 steps, the first a `goto`, each with the words to say. The job replays it with [[demo-video-replay]] in `--explore` mode, as a process of its own. A failed try goes back with the error, the steps and the controls the page showed. `demo builder max scene tries` is the limit. A scene that says far more than its word limit is a failed try, and so is a replay that runs past its time.
3. `explore_demo` replays the kept scenes together. A scene that only fails there is left out, and the rest are replayed again.

## The length target
Scenes are tried most valuable first: kept facets in the model's order, then extras. The first scene that would pass the target ends the list. The best scene stays even when it alone is too long. Once the target is filled, no further scene is tried. `narrated_seconds` estimates the length at 150 words a minute, with the words placed as [[demo-video-timing]] places them.

## What it writes, beside `scenes.json`
- `script.json`: the joined steps, named `<scene>.<step> <name>`.
- `narration.txt` and `cards.json`: one `[at <step name>]` paragraph per spoken step and a chapter per scene, as [[demo-video-cards]] reads them.
- `stills/`: up to three different pictures per scene, from the joined replay. A scene whose page never changes has one.
- `exploration.json`: scenes, stills, estimated length, what was left out and why, and each step the deny-list refused.

A cancel or a failure here leaves only `scenes.json`: the files are made in a hidden folder and then moved in.

## Limits
Only the dev server is explored, as the submitting admin, each replay with a fresh token. With `demo script default venue` at 8000 the job fails: a seeded account exists only inside a test-suite job ([[demo-seeded-recording]]). `demo builder replay timeout seconds` bounds one replay.
