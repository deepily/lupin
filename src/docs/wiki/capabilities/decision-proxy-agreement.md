---
capability: decision-proxy-agreement
pin_algorithm: py3.13.xaad549/ts5.9.3
pins:
  - cosa.agents.decision_proxy.agreement.forecast_agreement@cccd2465f2
  - cosa.agents.decision_proxy.agreement.reframe_blocks_promotion@d3696af9f0
  - cosa.agents.decision_proxy.agreement.reframe_rate@4186de5ee3
  - cosa.agents.decision_proxy.agreement.rule_agreement@983b5eae1a
  - cosa.agents.decision_proxy.config.neither_is_no_ruling_enabled@7ac15677c6
  - cosa.agents.decision_proxy.config.shadow_forecast_recording_enabled@d68b684497
  - cosa.agents.decision_proxy.config.neither_forecast_shadow_enabled@4b58abbbae
  - cosa.agents.decision_proxy.agreement.three_way_agreement@eee180a59b
  - cosa.agents.decision_proxy.shadow_stances.stored_three_way_stance@4b60e59295
  - cosa.agents.decision_proxy.shadow_stances.full_answer_stance@306c7d0243
  - cosa.agents.decision_proxy.agreement.ratification_skip_reason@35d3ffcb41
---
# Decision proxy agreement

The two agreements a proxy decision can be scored with, kept apart, and the switches around them ([[decision-proxy]], [[swe-team-orchestrator]]). The functions are pure: no database, no I/O.

The trust system is being retired. The SWE team orchestrator no longer calls the proxy: its confirmations only ask, and it writes no decision rows. No production code calls `forecast_agreement`, `rule_agreement`, `ratification_skip_reason`, `three_way_agreement`, `stored_three_way_stance`, `full_answer_stance` or `neither_forecast_shadow_enabled`.

## What it does
- `forecast_agreement( forecast_value, user_answer )` says whether the human's answer agreed with the proxy's forecast. A human approval scores True only when the forecast was `approved`, and a refusal scores True when the forecast was anything else. A `requires_review` forecast scores True whatever the human answered, because the human looked, which is what it asked for. A human approval with any other forecast, or none, scores False.
- `ratification_skip_reason( data_origin, metadata_json )` says why ratifying a row must not move the trust counters. It returns `practice row` for a synthetic origin. It returns `counted when answered` when the live gate already scored the answer, else None.
- `rule_agreement( action, user_answer )` says whether the answer agreed with the policy disposition. An `act` or `suggest` row implies approval: True when the human approved, False when not. It is None for a `shadow` or `defer` row and for a row nobody answered. It is stored in its own nullable `rule_agreement` column on `proxy_decisions`.
- "Rule" is one manager's reading, which the plan does not define more exactly.
- `shadow_forecast_recording_enabled` reads `decision proxy shadow forecast recording enabled`: True stores the proxy's forecast in a shadow row's decision value. The code default is false and the shipped INI sets it true. An absent key reads false, and an unreadable config prints one line and reads false (through the shared `read_switch`), so the row is still written.
- `neither_forecast_shadow_enabled` reads `decision proxy neither forecast shadow enabled`. The code default is false and the shipped INI sets it true. An unreadable config prints one line and reads false. Nothing calls this function, so the switch changes nothing and no code writes a three-way key on a decision row.
- `stored_three_way_stance( session, notification_id )` returns the stance dict stored on the ask's `prediction_log` row. With no row it returns status `no_forecast_row`, and with an empty column `not_recorded`. A value that is not a dict gives `malformed` and the stored type.
- `full_answer_stance( session, notification_id )` returns the value, confidence and probabilities of the full-answer baseline arm's finished forecast. With no arm row it returns status `no_baseline_row`. A row with no forecast or no ready time gives `unavailable` and its abstention reason. A forecast without the three probabilities, or whose value is not yes, no or neither, gives `no_probabilities`. Neither reader changes anything.
- `three_way_agreement( forecast_value, answer_stance )` compares the two stances with the yes/no comparator. It returns None when either side is missing or is not one of yes, no and neither. A comment on the answer does not change the score.
- `neither_is_no_ruling_enabled` reads `decision proxy neither means reframe enabled` (renamed from `decision proxy neither is no ruling enabled` on 24 Nov 2026). The code default is false; the shipped INI is true since 24 Nov 2026. Its one caller is `EngineeringStrategy`. When built with `stored_answers` and the switch on, it rebuilds each category's re-frame window. It reads the stances on stored decision rows whose `answer_source` counts as human. `reframe_blocks_promotion` says whether a category's last 20 asks hold more than 1 neither in 10. Nothing calls `EngineeringStrategy.note_stance`, so no new stance enters a window. While the rate is over the bar, `get_trust_level` holds the category at the level it had when the block began, so it cannot be promoted. Demotion still applies and the counters are never touched. With the switch off, the windows start empty.
- `reframe_rate( recent_stances )` returns the share of neither stances among the last `REFRAME_WINDOW` entries, 0.0 for an empty list.
- `reframe_blocks_promotion( recent_stances )` is True only when that rate is strictly above `REFRAME_BAR`, and False at the bar.
