---
capability: demo-builder-exploration-pieces
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.demo_builder.explore.Exploration@f01271ce7e
  - cosa.agents.demo_builder.explore.ExploreError@32048333ff
  - cosa.agents.demo_builder.explore.ReplayTimeout@dc2cb3cc3e
  - cosa.agents.demo_builder.explore.Take@f9d202d223
  - cosa.agents.demo_builder.explore.joined_script@5c35db3bf1
  - cosa.agents.demo_builder.explore.narration_text@36662800dc
  - cosa.agents.demo_builder.explore.spoken_line@afb4a660c7
  - cosa.agents.demo_builder.explore.spoken_seconds@2379cd306d
  - cosa.agents.demo_builder.explore.trouble_in@43a038c3c8
  - cosa.agents.demo_builder.explore.write_files@3e432bcea1
---
# Demo builder: the pieces of an exploration
The parts that [[demo-builder-exploration]] uses.

## The records
- `Take` is one scene that replayed. It holds the steps, the words said at each, and its length once narrated.
- `Exploration` holds the frame and the takes. It also holds the scenes dropped, the steps the deny-list refused, and the estimated seconds.
- `ExploreError` is an exploration that cannot go on, with the reason in plain words.
- `ReplayTimeout` is the kind for a replay that ran too long. It costs one scene, not the whole exploration.

## The words
- `spoken_line( text, limit=None )` makes the model's text one line. Square brackets are dropped and white space is collapsed.
- It returns an empty line for text with no word a voice could say.
- `spoken_seconds( text )` is the time a voice takes at the podcast's words-per-minute rate.

## The files
- `trouble_in( result )` returns the failed step and its reason. It returns None when the replay recorded.
- `joined_script( takes, frame )` joins the kept scenes' steps into one script with the demo's title and venue.
- `narration_text( lines )` writes a talk track as `narration.txt` holds it. Each line with words is one paragraph, led by its `[at ...]` mark.
- `write_files( directory, scene_list, found, result )` writes the exploration's files into a folder and returns the content of `exploration.json`.
