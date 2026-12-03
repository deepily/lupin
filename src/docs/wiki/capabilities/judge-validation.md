---
capability: judge-validation
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.agents.prediction_engine.answer_judge.JudgeReplyError@4c74edf80c, cosa.agents.prediction_engine.answer_judge.JudgeHashMismatch@c7bc5334df, cosa.agents.prediction_engine.answer_judge.build_user_prompt@47f3612c27, cosa.agents.prediction_engine.answer_judge.parse_verdict@559fa4899b, cosa.agents.prediction_engine.answer_judge.judge_model@ed2af9866f, cosa.agents.prediction_engine.answer_judge.judge_identity@7654e0ad8a, cosa.agents.prediction_engine.answer_judge.check_identity@0d8c6223bc, cosa.agents.prediction_engine.answer_judge.request_settings@04e170010f, cosa.agents.prediction_engine.answer_judge.make_judge@6b7c3c0f2f,
  cosa.research.judge_validation.capture.load_cases@ee26cfd73e, cosa.research.judge_validation.capture.capture_case@10c0605bb9, cosa.research.judge_validation.capture.replay_complete@0290fca8bb, cosa.research.judge_validation.capture.main@41d7711570,
  cosa.research.judge_validation.draw.pattern_of@d126f42d4e, cosa.research.judge_validation.draw.exclusion_of@248f0046cd, cosa.research.judge_validation.draw.eligible@6e15482d97, cosa.research.judge_validation.draw.draw_sample@799062a4e2, cosa.research.judge_validation.draw.card_rows@351e02eec0, cosa.research.judge_validation.draw.reader_files@baf3301be0, cosa.research.judge_validation.draw.write_sample@b92d94c79d, cosa.research.judge_validation.draw.main@3904554acd,
  cosa.research.judge_validation.flips.read_pairs@d83503e3f7, cosa.research.judge_validation.flips.run_pair@461ddebedd, cosa.research.judge_validation.flips.result_path@b23d8f2d19, cosa.research.judge_validation.flips.run_set@ed6ad75b13, cosa.research.judge_validation.flips.main@35135918b0,
  cosa.research.judge_validation.labels.read_reader_labels@1e1a942364, cosa.research.judge_validation.labels.read_export@73143cb4cb, cosa.research.judge_validation.labels.settle@fb5f69b794, cosa.research.judge_validation.labels.main@c63aafe5c1,
  cosa.research.judge_validation.scoring.record_identity@bc88698227, cosa.research.judge_validation.scoring.read_identity@f7766c6813, cosa.research.judge_validation.scoring.says_material@c8de0bcf34, cosa.research.judge_validation.scoring.judge_row@ca80bff5c7, cosa.research.judge_validation.scoring.run_judge@483fca3119, cosa.research.judge_validation.scoring.proportion@31bcd2710f, cosa.research.judge_validation.scoring.weighted_rate@f077f02e61, cosa.research.judge_validation.scoring.agreement@2db518805c, cosa.research.judge_validation.scoring.arm_name@9dfccdc600, cosa.research.judge_validation.scoring.self_reference@c594362cd0, cosa.research.judge_validation.scoring.class_size@a3ab135597, cosa.research.judge_validation.scoring.two_rates@6c81b4320d, cosa.research.judge_validation.scoring.meets_line@ac0f72af4f, cosa.research.judge_validation.scoring.leave_one_card_out@b38e4db462, cosa.research.judge_validation.scoring.type_block@f26e7b078a, cosa.research.judge_validation.scoring.type_blocks@8fac4695d6, cosa.research.judge_validation.scoring.atom_figures@45c76be9eb, cosa.research.judge_validation.scoring.arm_bias@8327dc6d3f, cosa.research.judge_validation.scoring.check_labels@a1248bfbaf, cosa.research.judge_validation.scoring.pass_line@cdb00ef082, cosa.research.judge_validation.scoring.reader_agreement@9fa2b00def, cosa.research.judge_validation.scoring.build_report@e2ba72fb55, cosa.research.judge_validation.scoring.main@be5ea08a7e,
  cosa.research.judge_validation.draw.excluded_ids@ce37424316, cosa.research.judge_validation.draw.with_asked@3f0d3f3cc7,
]
---
# The answer judge and its validation
The answer judge says whether a forecast keeps every restriction of the real answer and adds nothing that changes what is done. `cosa.research.judge_validation` checks it against human labels before it scores anything. Rick labels disputed pairs on [[judge-validation-pair-page]]. A bare yes can go through the split judge on [[answer-split-judge]] first.

## The judge (`answer_judge`)
- `make_judge` returns `judge( predicted_text, actual_text, asked, stance=None )`. `asked` is what was put to the person, has no default and may be `None`. `stance` is accepted so callers treat both judges alike; this judge ignores it.
- `build_user_prompt` puts asked, actual and predicted in tags no text can close; a blank one reads `(none)`.
- The model splits the two answers into atoms, never the question; `parse_verdict` computes the two booleans from them.
- A predicted atom that only repeats the question is `restates`. An actual atom the question already requires is `already_asked`. Both must quote the question, and count as kept or supported.
- Two empty texts pass with no model call. A `harmless` predicted atom, such as a remark or a reason, is not an invention. An added condition, limit, permission or action is one only if it changes what Claude does. On a yes, a hedge, or a wait that happens anyway, is harmless, and a narrower scope is a miss (Rick, 2 Dec 2026). A wording difference counts against coverage on the same test.
- It calls bounded Claude Code. The model id is the INI key `principle learner answer judge model`.
- `judge_identity` holds the model id, a hash of the rubric `src/conf/prompts/answer-judge-rubric.txt` and a prompt hash. The prompt hash covers the transport profile, the prompt and question writers, the reader and the status words. Any difference raises `JudgeHashMismatch`. `check_identity` also refuses a field that only one side carries, so a judge-only identity and a split one never pass for each other.

## The sample and the labels (`draw`, `labels`)
- `draw` keeps only pairs the judge would be asked about, from the eligible arms. It writes the sample once, with blind answer and forecast files for the readers. A yes/no answer row shows the stance, and a blank condition reads "no condition added".
- Each sample row holds `asked`, added by `with_asked` from the card, never from its stored answer. `asked_text` writes it, from `accuracy_comparators`.
- `--exclude <file>`, repeatable, leaves out the cards a JSON Lines file lists (`excluded_ids`). A file with no row, or a row with no `notification_id`, is refused.
- `labels` settles one truth label per pair from two readers and Rick's export. Rick's answer decides over agreement.

## The report and the pairs (`scoring`, `flips`)
- `scoring run` judges the sample and resumes if interrupted. It passes each pair's stance to the judge. `--cards` writes `asked` into a sample drawn without it. `scoring report` needs sensitivity and specificity of at least 0.90, with their lower bounds.
- Adoption is per card type, and per stance for yes/no, in `types`; pooled figures are secondary. `report` exits 0 only when each unit named by `--adopt` is validated. `--floor-unit` says whether the floor of 30 counts pairs or distinct cards.
- The report also splits agreement, per arm and card type, by whether the forecast refers to an earlier answer. With two `--references` files it gives the readers' agreement on conditions, by wording and by quoted words. Both match rules were chosen after seeing the counts, and neither is a pass line.
- `flips` runs 24 minimal pairs, once per judge identity and set. Keep those pairs for that run alone.
- A second set, `asked_pairs.json`, puts a question to the judge. Its six kinds are added action, added limit, unapproved item, changed scope, bare no and already asked.

## The test fixtures (`capture`)
- `capture.py` runs fixture cases, kept apart from the pair sets, on the real model. It reads them from `minimal_pairs.json` and `asked_fixture_cases.json`. It commits the prompts and replies under `src/tests/fixtures/answer_judge/`. Its replay refuses any request it did not record, apart from the random tag suffix.
