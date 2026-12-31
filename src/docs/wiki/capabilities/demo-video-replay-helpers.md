---
capability: demo-video-replay-helpers
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.demo_video.demo_replay.DeniedStep@ffb5a22880
  - lupin_mcp.demo_video.demo_replay.ReplayError@7b8573133f
  - lupin_mcp.demo_video.demo_replay.choose_venue@a07c6cfc4b
  - lupin_mcp.demo_video.demo_replay.demo_folder@43566a08e6
  - lupin_mcp.demo_video.demo_replay.element_words@b452ea9aa7
  - lupin_mcp.demo_video.demo_replay.make_demo_id@1030cfe6ba
  - lupin_mcp.demo_video.demo_replay.read_settings@c1d188e6c4
  - lupin_mcp.demo_video.demo_replay.run_step@392bd6eb0e
  - lupin_mcp.demo_video.demo_replay.save_outline@7f512ede28
  - lupin_mcp.demo_video.demo_replay.still_name@c02c8c1648
  - lupin_mcp.demo_video.demo_replay.venue_url_key@32804f51ae
  - lupin_mcp.demo_video.demo_replay.write_timeline@abf87b41e5
  - lupin_mcp.demo_video.demo_script.ScriptError@068775c15b
  - lupin_mcp.demo_video.demo_script.denied_word@97171a5499
  - lupin_mcp.demo_video.demo_script.load_script@2beae6a0c9
---
# Demo script replay: the helpers
The smaller parts of [[demo-video-replay]].

## The script and its checks
- `load_script( path )` reads a script file and checks it. It raises `ScriptError` for a file that cannot be read, is not JSON, or fails the check.
- `denied_word( *texts, seeded=False )` returns the first denied word a text holds. Long words match anywhere. Short ones match only when they stand alone.
- A seeded demo looks only for the always-denied words.
- `DeniedStep` is a step the browser met and refused, because its element names a denied word.
- `element_words( element )` reads the words an element shows or carries. It also reads the control around it and what lies under its centre.

## Settings and venues
- `read_settings( config )` returns the release, the default venue, each venue's address and the click pause. It raises `ReplayError` for a missing key.
- `ReplayError` is a replay that cannot start or finish, with the reason in plain words.
- `venue_url_key( venue )` names the key that holds an address. `choose_venue( flag, script, default )` picks the flag, else the script's venue, else the default.

## The run and its files
- `run_step` does one step on the page. `make_demo_id` returns `demo-YYYYMMDDTHHMMSSZ-xxxx` from the UTC time and four hex digits.
- `demo_folder( project_root, release, demo_id )` returns `io/demo-videos/<release>/<demo id>`. An id with anything but letters, digits and dashes raises `ReplayError`.
- `still_name( number )` is `still-<number>.png`, numbered from 1. `save_outline` writes `outline.json`, the controls the page shows now, when the page can still say.
- `write_timeline` writes `timeline.json` with the version, demo id, venue, title and video name. It also holds the action times and `tail_seconds`. A typed value is never kept.
