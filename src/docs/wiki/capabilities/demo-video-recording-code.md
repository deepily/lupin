---
capability: demo-video-recording-code
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.test_suite.demo_recording.DemoRecordingPlan@7101f7e416
  - cosa.agents.test_suite.demo_recording.collect_recording@96af9d01d2
  - cosa.agents.test_suite.demo_recording.plan_recording@a70570f094
  - cosa.agents.test_suite.demo_recording.read_row@3e1e2c5bbd
  - cosa.agents.test_suite.demo_recording.ready_card@4475441102
  - cosa.agents.test_suite.demo_recording.suite_args@2690d3453b
  - cosa.agents.test_suite.demo_recording.suite_env@ba8682d62c
  - lupin_mcp.demo_video.timeline.ActionTimeline@5b29344301
  - lupin_mcp.demo_video.timeline.action_targets@036a3b89ff
  - lupin_mcp.demo_video.timeline.describe_target@7d962aae47
  - lupin_mcp.demo_video.timeline.hold_before_click@41f1792321
  - lupin_mcp.demo_video.timeline.read_click_pause@449edd3003
  - lupin_mcp.demo_video.timeline.record_demo_timeline@a220472552
  - lupin_mcp.demo_video.timeline.recording_actions@abd3617edd
---
# Demo video recording: the code
The two modules behind [[demo-video-recording]].
## Who is recorded
`cosa.agents.test_suite.demo_recording` decides who is recorded and what is kept.
- `plan_recording` returns a `DemoRecordingPlan`, or the reason there is none. `read_row` reads the row from the store and never raises.
- `suite_args` and `suite_env` give the recording suite its video flags and the timeline switch.
- `collect_recording` copies the one video and timeline to the row's folder. `ready_card` words the card that says so.
## The timeline
`lupin_mcp.demo_video.timeline` times the browser actions.
- `record_demo_timeline` is the body of the E2E fixture `demo_action_timeline`. `recording_actions` watches the Playwright methods that `action_targets` lists, and puts them back on exit.
- `ActionTimeline` holds the actions. `describe_target` names what each was aimed at and never repeats typed text.
- `hold_before_click` keeps the picture still before a click, for the time `read_click_pause` returns.
