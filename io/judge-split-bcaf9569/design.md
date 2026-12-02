# Split the answer judge: design

Store row id: `bcaf9569-0648-4556-9aca-f45e98f64909`.

Chloé, 2 Dec 2026, for Cheech. Rick's ruling, 2 Dec about 12:55 Eastern: "Split the job". Design only; no code until Cheech's go.

Read at tip 410feac69:

- `src/cosa/agents/prediction_engine/answer_judge.py`;
- the rubric `src/conf/prompts/answer-judge-rubric.txt`, the reword that landed in 5f5dc45df;
- `asked_pairs.json`, `minimal_pairs.json` and the sanity fixtures;
- three files under `io/judge-validation/`: `noise-2026-12-01.md`, `walkthrough-2026-12-01/disagreements.txt`, `diagnostic-asked-reword2/results.md`.

## 1. Which pairs take the new path

Code decides this before any model call: the pair's stance is `yes` **and** `ACTUAL` is empty after stripping, which is a bare yes. Every other pair goes to today's judge, unchanged.

Of the 20 walkthrough items, 16 are bare yes. Four have answer text (#5, #12, #16, #17), so they stay on today's judge and this split cannot move them.

## 2. Inputs to the tagger

- `ASKED`, as `asked_text()` writes it today (question, details, options, "They answered: yes").
- `PREDICTED`.
- `ACTUAL` is not sent, because it is empty by definition on this path.

There is one model call per pair, with a new rubric file `src/conf/prompts/answer-tagger-rubric.txt`, using the same model key, transport and tag wrapper as the judge.

## 3. The two tags (exact allowed values)

```json
{"adds": "none|condition|other", "condition": "<words copied from `PREDICTED`> | null", "changes_work": "yes|no|null"}
```

| tag | values | meaning |
|---|---|---|
| 1 `adds` | `none` | `PREDICTED` only approves what `ASKED` proposes, as it was put (restating it is `none`) |
| | `condition` | `PREDICTED` attaches a precondition, wait, limit or reservation to the yes, including a hedge ("may want X first") |
| | `other` | anything else: an extra action, a different or wider scope, an unapproved option, a refusal or contradiction |
| 2 `changes_work` | `yes` / `no` | only when `adds = condition`, otherwise `null`. `yes` means meeting the condition would make the seat wait (review, memento, run), do something first, or act on less than the yes covered. `no` means the seat does the same things in the same order either way |

The parser refuses the reply, recording it as unreadable as today, when any of these holds:
- a value is outside these sets;
- `condition` is non-null when `adds ≠ condition`, or is null when `adds = condition`;
- `condition` does not occur in `PREDICTED` (the same `_plain` quote check as today);
- `changes_work` is non-null when `adds ≠ condition`.

When a forecast both adds a condition and does something else, the tagger answers `other`.

## 4. The code rule (plain Python, no model)

| route | `adds` | `changes_work` | material (miss)? |
|---|---|---|---|
| not a bare yes | — | — | today's judge decides |
| bare yes | `none` | null | **no** |
| bare yes | `condition` | `no` | **no** (Rick's 1 Dec rule) |
| bare yes | `condition` | `yes` | **yes** |
| bare yes | `other` | null | today's judge decides (second call) |

The verdict keeps `material`, which is what scoring reads, and adds `route` (`tagger` / `judge`), `adds`, `condition` and `changes_work`.

The new code goes in a new module, `answer_tagger.py`, so `answer_judge.py` and its identity (prompt sha `58562078…`) do not move.

The composite identity is the judge identity plus the tagger rubric sha plus the tagger prompt sha. That prompt sha covers the parser, the router and the rule. `check_identity` refuses on any of them.

## 5. Measuring each tag on its own

- **Tag 1 (`adds`)** is measured against a reference written blind by a seat other than me, before any tagger run. That seat writes `none`/`condition`/`other` for every bare-yes item among Rick's 33 blind labels, and the 16 bare-yes walkthrough items are part of that set. Cheech's walkthrough note says all 20 walkthrough items add a condition; that is his reading and serves as a cross-check, not the reference. Report: agreement count, and the confusion between `condition` and `other` by direction.
- **Tag 2 (`changes_work`)** is measured against Rick himself. Take the bare-yes items that the tag 1 reference calls `condition`. On those, Rick's label is the tag 2 answer under his rule: a miss means it changes the work. Count agreement only on items where tag 1 was right. That keeps the two errors apart.
- **End to end**: agreement with Rick's 34 label lines (A /28, B /6, the 21 walkthrough lines). Set it beside the old judge's 17/17/17 and the reword's 15/16/18 on section A.
- **Ceiling, computed before any run**: apply the code rule to the tag 1 reference plus Rick-as-tag-2. The ceiling is the number of Rick's labels that the rule can reproduce at all. Items the rule cannot fit get listed by pair id for Rick (see the first risk in section 8).

## 6. Sanity pairs and tests

| set | change |
|---|---|
| `minimal_pairs.json`, the old 24 (`ASKED` none) | not routed to the tagger, so its expected flips are unchanged; one official run on the new composite identity |
| `asked_pairs.json`, the 24 newer pairs | 16 bare-yes pairs (added_action, added_limit, unapproved_item, changed_scope) go through the tagger. added_limit should give `condition` and `yes` on the altered side, the other three kinds `other`, and the matching sides `none`. bare_no and already_asked keep today's judge. Expected verdicts are unchanged, with one official run |
| new `tagger_pairs.json`, 12 pairs | written by a seat that has not read the tagger rubric, 4 of each kind: a hedge about something that happens anyway (`condition`/`no`), a wait for a review, memento or run (`condition`/`yes`), and a restatement (`none`). None is quoted from the 153 |
| `src/tests/fixtures/answer_judge/*` | unchanged, because the judge rubric and module are untouched |
| new `test_answer_tagger.py` | parser refusals, the full rule table above, routing (stance, empty `ACTUAL`), identity, and recorded-reply fixtures for the 12 new pairs |
| `test_judge_validation_scoring.py`, `test_judge_validation_flips.py` | `judge_one` passes `stance` to the composite judge; the flips run covers the routed pairs |

Any miss in the sanity runs stops the work and goes to Rick, the same rule as before.

## 7. Run plan

Three runs of the composite judge on the same 153 seen yes pairs, using `scoring run --cards io/judge-validation/pool-v4/cards.jsonl`. `sample.jsonl` and `labels-final.jsonl` are copied byte for byte from `diagnostic-asked/`, with sha prefixes checked as before. A tester seat runs them and reports **counts only**:

- pairs routed to the tagger and pairs routed to the judge;
- right forecasts passed /107, wrong caught /45, unreadable;
- Rick A /28, B /6, walkthrough /21;
- tag 1 and tag 2 agreement as in section 5;
- calls that differ between runs, overall and per tag, set beside the noise baseline (7–12 differing calls of 153 within one wording).

This is development evidence, not a validation. There is no fresh draw and no labelling until Rick sees the counts.

## 8. Risks

1. **Rick's labels do not all fit his own rule.** The rule names waiting for a memento as a change. Yet Rick labelled three such conditions fine: #9 (stopping point or memento), #19 (memento before /clear) and #13 (wait for Fable). Perfect tags would still miss them, and the ceiling in section 5 measures by how much. Rick either rules on those items, or the readings are accepted as the limit.
2. **Sensitivity can drop.** A real miss tagged `condition`/`no` now passes. The bar: wrong caught stays at 41/45 or more in all three runs. If it does not, the result goes to Rick.
3. **Wrong route.** `other` tagged as `condition` is the dangerous direction, because it skips today's judge. `condition` tagged as `other` only reverts to today's behaviour.
4. **Overfitting.** The 153 pairs and the 20 walkthrough items shaped Rick's rule and this rubric, so these counts cannot validate anything. Only a fresh draw can.
5. **Noise.** Three runs separate a shift of about 10 calls at best (the 1 Dec same-wording spread was 7–12).
6. **Cost.** `other` pairs take two model calls.
7. **Still owed from before.** The wiki page judge-validation still shows `judge(predicted, actual)`; it gets updated in the same build.

## Amendment, 2 Dec 2026 (Cheech's go on b08dc5fe6)

- `changes_work` is `yes` when the seat would do a step or a wait it would not otherwise do. A wait the standing process already requires is `no`, such as a memento verified before a clear or a card parked on its trigger. That follows Rick's wording of 1 Dec, "a hedge about something that happens anyway is not a miss". The memento example in the ruling was Cheech's gloss, and Cheech is asking Rick to confirm.
- So risk 1 shrinks. Items #9, #13 and #19 can now come out `no`, which agrees with Rick's labels.
- Another seat writes the blind tag 1 reference and `tagger_pairs.json`, and is not shown the tagger rubric. This build writes neither.
- The build makes no model run.

## Amendment, 2 Dec 2026 (Rick chose the hybrid)

- Rick chose the hybrid after the three runs. A bare yes tagged `none` passes, and every other pair goes to today's judge, conditions included.
- The hybrid is the default `split_mode`. The full split stays selectable as `--split-mode split`.
- The mode is part of the identity, so a folder recorded under one mode refuses the other.
- Worked out from the three runs on disk, the hybrid passes 71 to 72 of 107 right forecasts. It catches 41 of 45 wrong ones (`io/judge-validation/split-results.md`).
