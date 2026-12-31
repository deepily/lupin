---
capability: demo-video-gallery-and-narration
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.demo_narration.gallery.list_videos@3dda2113ad
  - cosa.agents.demo_narration.gallery.main@ceadd2db9b
  - cosa.agents.demo_narration.gallery.pr_list@b15c591318
  - cosa.agents.demo_narration.gallery.row_id_of@052b0c4a81
  - cosa.agents.demo_narration.gallery.store_title@12dce1874c
  - cosa.agents.demo_narration.job.DemoNarrationJob@ce63039a0c
  - cosa.agents.demo_narration.job.amend_row@05e568fb17
  - cosa.rest.db.repositories.task_repository.amend_in_own_session@1ff3f6b1aa
  - cosa.rest.routers.demo_videos.demo_video_list@1ea1bc972a
  - cosa.rest.routers.demo_videos.demo_video_status@43a0d68cd3
  - cosa.rest.routers.demo_videos.narrate_demo_video@a340509df9
  - cosa.rest.routers.pages.page_demo_videos@ef6a66031a
  - cosa.rest.routers.pages.page_tasks_narrate@a4d3d8c7f7
---
# Demo video gallery and narration

How a recorded demo video is listed and narrated on request. The folder's rules and the clean-up are on [[demo-video-folder]]. The recording is [[demo-video-recording]] and the join is [[demo-video]].

## Routes
- `GET /api/demo-videos` (`demo_video_list`) lists every video on disk, newest first. `GET /api/demo-videos/{video_id}` (`demo_video_status`) describes one, by its full row id or its demo id. An id with no recording answers `found` false, not a 404.
- `POST /api/demo-videos/{video_id}/narrate` (`narrate_demo_video`) queues one narration job. Only a signed-in admin may call it, because it buys speech. It answers 404 with no recording. It answers 409 when there is no narration text, the video is already narrated, or a narration is running.
- `page_demo_videos` serves `/app/demo-videos`. There an admin sees a microphone on each silent video that has a narrate link. It opens a pop-up, and only its Yes sends the narrate request. `page_tasks_narrate` serves `/app/tasks/narrate`, which changes nothing until its button is pressed.

## The job
- `DemoNarrationJob` voices the narration, joins it and links the result on the row, when there is one. It calls no language model. An explainer's run passes `needs`, `spoken_fn` and `note_fn`: the files required, the words voiced and extra card text. `do_all` runs it, and `last_question_asked` is its line in the queue.
- `amend_row` appends the note to the row through `amend_in_own_session`. That function opens its own database session and returns False for a missing row or a status the caller skips.

## The gallery and the PR list
- `list_videos` builds the gallery's entries. A feature demo has no ticket, so it is tagged and its Narrate link carries the demo id. A process explainer's folder is tagged, links its viewer and has no Narrate link. `out_of_date` marks a `narrated.mp4` older than an input. `store_title` looks a title up in the task store and never raises. `row_id_of` reads the full ticket id from the timeline.
- `pr_list` writes the "Demo videos" section of a PR to main, linking the viewer when there is no video, and `main` prints it. It leaves a `pr-listed` file in each folder it names.

## Don't
- Don't expect the PR list's links to work elsewhere. They point at this host. A published video has its own public link ([[demo-video-drive-publishing]]).
