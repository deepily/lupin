---
capability: demo-video-drive-publishing
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.demo_narration.publish.PublishRefused@5783f5d50b
  - cosa.agents.demo_narration.publish.load_settings@c606af1e6f
  - cosa.agents.demo_narration.publish.check_folder_name@4bbb4ee998
  - cosa.agents.demo_narration.publish.check_key@dedf83689a
  - cosa.agents.demo_narration.publish.drive_name@0ab4f4deff
  - cosa.agents.demo_narration.publish.video_entry@d654c16d39
  - cosa.agents.demo_narration.publish.marker_for@68c1340c8d
  - cosa.agents.demo_narration.publish.set_video_link@014dcc8c1c
  - cosa.agents.demo_narration.publish.pages_asking_for@e00bcb7a4f
  - cosa.agents.demo_narration.publish.write_links@22e6aaef23
  - cosa.agents.demo_narration.publish.publish_video@28b4acc6c0
  - cosa.agents.demo_narration.publish.main@40da2573a9
---
# Publishing videos to Google Drive

A person publishes a named narrated video to one public folder on their own Drive. Setup, commands and settings are in `src/docs/agents/video-publishing-google-drive.md`. The Drive calls are `DrivePublisher`'s ([[podcast-drive-publishing]]).

## The command
- `python -m cosa.agents.demo_narration.publish` (`main`) has `publish`, `takedown` and `close`. Each is a dry run without `--apply`. It exits 0, 1 for a Drive failure and 2 for a refusal (`PublishRefused`).
- `load_settings` reads `video publish to google drive` (off by default), `video drive folder name` and the podcasts' token path.
- `check_folder_name` refuses a folder with more than one level, and the podcasts' top folder.

## What goes out
- `check_key` accepts `<release>/<folder>`. `video_entry` accepts only a current `narrated.mp4` ([[demo-video-folder]]).
- `drive_name` is fixed by the key, so `publish_video` replaces the same Drive file and the link stays.

## Links in pages
- `marker_for` gives the line a page under `src/docs` holds. `pages_asking_for` finds those pages, and `write_links` rewrites them with `set_video_link`.

## Don't
- Don't publish from a job or a hook. A person names each video after watching it.
- Don't trash a file to take it down; a trashed file still opens by its link. Use `takedown`.
