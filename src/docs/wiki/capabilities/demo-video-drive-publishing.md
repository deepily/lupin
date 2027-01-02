---
capability: demo-video-drive-publishing
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.demo_narration.publish.PublishRefused@5783f5d50b
  - cosa.agents.demo_narration.publish.load_settings@1ad8d63be4
  - cosa.agents.demo_narration.publish.check_folder_name@00ffda59f7
  - cosa.agents.demo_narration.publish.check_key@e7c689e691
  - cosa.agents.demo_narration.publish.drive_name@0ab4f4deff
  - cosa.agents.demo_narration.publish.published_name@48b1e75a3a
  - cosa.agents.demo_narration.publish.claim_take@fb68c80240
  - cosa.agents.demo_narration.publish.video_entry@b63f84d1b7
  - cosa.agents.demo_narration.publish.marker_for@68c1340c8d
  - cosa.agents.demo_narration.publish.set_video_link@014dcc8c1c
  - cosa.agents.demo_narration.publish.pages_asking_for@e00bcb7a4f
  - cosa.agents.demo_narration.publish.write_links@22e6aaef23
  - cosa.agents.demo_narration.publish.publish_video@5590c4124c
  - cosa.agents.demo_narration.publish.complete_record@827fa05626
  - cosa.agents.demo_narration.publish.read_record@c7db313a06
  - cosa.agents.demo_narration.publish.write_record@72eec77fc5
  - cosa.agents.demo_narration.publish.main@9abed3ed63
---
# Publishing videos to Google Drive

A person publishes a named narrated video to one public folder on their own Drive. Setup, commands and settings are in `src/docs/agents/video-publishing-google-drive.md`. The Drive calls are `DrivePublisher`'s ([[podcast-drive-publishing]]).

## The command
- `python -m cosa.agents.demo_narration.publish` (`main`) has `publish`, `takedown`, `rename` and `close`. Each is a dry run without `--apply`. It exits 0, 1 for a Drive failure and 2 for a refusal (`PublishRefused`).
- `load_settings` reads `video publish to google drive` (off by default), `video drive folder name` and the podcasts' token path. `check_folder_name` refuses a folder with more than one level, and the podcasts' top folder.

## What goes out
- `check_key` accepts `<release>/<folder>`. `video_entry` accepts only a current `narrated.mp4` ([[demo-video-folder]]).
- `published_name` names a file for its narration time, title and take. `claim_take` gives each published version its take number. `publish_video` finds the key's file by its saved id or `video_key` app property, so a second publish keeps the link. `drive_name` is the older name, still used to find a file uploaded before names were descriptive.
- `read_record` and `write_record` keep the folder ids, file ids, names and takes in `src/conf/keys/google-drive-video-ids.json`, by video key. `takedown` and `close` work from them and read the result back. `complete_record` fills in title, narration time and take for a video saved without them. `rename` then renames it in place, only when Drive's sha256 of the file matches the local video.

## Links in pages
- `marker_for` gives the line a page under `src/docs` holds. `pages_asking_for` finds those pages, and `write_links` rewrites them with `set_video_link`.

## Limits
- A job or a hook never publishes, because a person names each video after watching it. A trashed file still opens by its link, so `takedown` deletes it.
