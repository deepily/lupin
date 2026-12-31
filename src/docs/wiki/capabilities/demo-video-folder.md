---
capability: demo-video-folder
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.demo_narration.video_folder.claim_narration@6d71e7614e
  - cosa.agents.demo_narration.video_folder.demo_root@e34365c1f1
  - cosa.agents.demo_narration.video_folder.describe_video@d1be58f131
  - cosa.agents.demo_narration.video_folder.find_video_folder@7f552def2c
  - cosa.agents.demo_narration.video_folder.is_narrated@edda8e9117
  - cosa.agents.demo_narration.video_folder.is_narrating@4abd9e3370
  - cosa.agents.demo_narration.video_folder.narrate_link@b5238e89e2
  - cosa.agents.demo_narration.video_folder.read_title@4070da4f3b
  - cosa.agents.demo_narration.video_folder.relative_name@d4e609242a
  - cosa.agents.demo_narration.video_folder.renew_narration@e771298385
  - cosa.agents.demo_narration.video_folder.release_narration@96a4c61149
  - cosa.agents.demo_narration.video_folder.resolve_folder@75fbd82b7a
  - cosa.agents.demo_narration.video_folder.short_title@11adedb1dc
  - cosa.agents.demo_narration.video_folder.view_link@dbebf46436
  - cosa.agents.demo_narration.video_folder.write_title@aa9b037bf8
  - lupin_mcp.demo_video.retention.is_held@ada3fcf564
  - lupin_mcp.demo_video.retention.main@61f12fe562
  - lupin_mcp.demo_video.retention.sweep@c977a6cedd
  - lupin_mcp.demo_video.retention.tier_of@fed6898a13
  - lupin_mcp.demo_video.retention.video_folders@1bfa9b73b3
  - cosa.agents.demo_narration.video_folder.folder_name_of@e94e13b179
  - cosa.agents.demo_narration.video_folder.is_feature_demo@ba8e520f94
---
# Demo video folder
The rules every reader of a demo video folder shares, and the sweep that deletes old ones. The gallery is [[demo-video-gallery-and-narration]].
## The folder
- `demo_root` is `io/demo-videos` in the project root. `resolve_folder` turns a caller's text into a folder confined there. `relative_name` is the reverse.
- A video's id is a full row id, or a feature demo's own id, such as `demo-20261217T170000Z-a1b2`. `is_feature_demo` tells them apart and `folder_name_of` names the folder.
- `find_video_folder` finds an id's recording across releases, and takes the newest. `describe_video` says what it holds. Both refuse any other id.
- `is_narrated` is true only when `narrated.mp4` is no older than the video, narration, timeline, cards file and scene copy. So a changed file allows a new narration.
- `claim_narration( directory, owner, wait_seconds=0 )` writes a marker holding the owner's job id, under a file lock, so one of several callers wins. `is_narrating` reads it. A marker older than 15 minutes no longer counts. A claim taken for a queued job sets the marker `wait_seconds` ahead, and the owner's first renewal brings it back.
- `renew_narration( directory, owner )` freshens the marker and `release_narration( directory, owner )` removes it, each only for the job that holds it. An empty marker counts as another run's.
- `read_title` takes `title.txt`, then the row's title from the store, then the folder name. `write_title` saves the short form that `short_title` cuts. `view_link` and `narrate_link` build the links.
## Clean-up
- `sweep` deletes a silent video folder once nothing in it changed for `demo video silent retention days`. `tier_of` decides. A narrated, PR-listed or held folder is always kept. `video_folders` finds folders with a video or an explainer's scene copy, and skips links. `is_held` holds an explainer folder while a run works in it, notes are unanswered, or edited words are not copied back.
- `main` of `lupin_mcp.demo_video.retention` is a dry run unless `--apply` is given. It deletes nothing when the key is missing or below 1. The same run clears old saved speech ([[process-explainer-voices]]).
