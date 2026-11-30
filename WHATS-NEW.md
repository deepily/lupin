# What's New

The full narrative for the current release. The README carries a short summary and links here.

The narratives for earlier releases are archived at the end of [VERSION-HISTORY.md](VERSION-HISTORY.md), under "Full release narratives". For the older per-feature changelog, see [CHANGELOG.md](CHANGELOG.md).

---

> **The trust system is obsolete as of v0.2.4.** v0.2.5 removes the decision proxy, its ratification and trust pages and its two tables. See [the decision record](src/docs/decisions/2026.11.29-trust-system-removed.md). Entries below are left as written.

## What's New in v0.2.4 — forecasts measured against real answers, a principle learner with a judge, and a test VM you can promote with one button

v0.2.4 ran from 17 to 29 November 2026: 1,496 commits (1,173 without merges) across 1,451 files. It asked whether the decision proxy can forecast Rick's answers well enough to act on them. It measured that against real answers. Most added context did not help, and on yes/no questions always answering yes still beats the predictor. A second line of work built a principle learner, gold labels to grade it, and a judge to score forecasts by meaning. Those measurements are the evidence for retiring the trust system in v0.2.5.

**Online preference learning, measured**

- **The replay base fixed first**. 2,306 of 3,608 past asks had no question vector, so only 1,302 could be replayed. All 3,608 now carry vectors from one encoder version.
- **Context arms compared**. Of 1,083 asks the question alone gets 392 right. Adding the answer gets 384. Adding the options gets 392, adding history 389, and adding principles 358. No added context helps.
- **The yes/no baseline still wins**. Always answering yes beats the predictor on yes/no questions in every column of the four-column report.
- **Whole answers forecast by a model**. Over the 1,926 cards of record, Haiku forecasts 1,248 full answers right against 1,072 for the old baseline. On 500 cards drawn before any call, Haiku, Sonnet and Opus score 65.6%, 66.2% and 66.6%; the model choice is still open.
- **Multiple choice**. 372 of 1,154 answered cards carry only typed write-ins and cannot be scored. On the 782 that can, Haiku is right 83.8% of the time, against 81.2% for always picking the recommended option.
- **Behind switches**. Phases six, seven, eight and twelve of the remediation plan landed. Phases six and seven are on for live measurement; phase eight and the three-way forecast record in shadow.
- **Joins that work**. Proxy decision rows now carry the id of the notification that asked. Before the fix, 0 of 70,583 rows joined.

**The principle learner and its judge**

- **Principles extracted**. The extractor was tested live and files principles under 14 headings Rick approved. An archive replay of 1,926 asks stopped at 1,000 when principles passed their limit, and Rick ruled to stop before the second layer. The paper is in `src/rnd/v0.2.4/2026.11.17-principle-learner-research/`.
- **Gold labels**. Two AI readers labelled 856 items and agree on 829 (kappa 0.957). Rick labelled a blind share on an offline page. The labels are frozen, with a 257-item held-back slice.
- **A judge that reads meaning**. The meaning labeller scores kappa 0.920 untuned and 0.937 tuned on the held-back slice. Given the question, the judge passes 65 of 107 right yes forecasts and catches 41 of 45 wrong ones on the seen sample. It missed validation on yes answers, so its wording is still being reworked.

**The trust system: measured, then planned for retirement**

- Four trust defects were fixed, and a survey of the trust data asked what it is worth. The [retirement plan](src/rnd/v0.2.4/2026.11.29-trust-system-retirement-plan.md), with Rick's five rulings, removes the code, pages, settings, tests, docs and two database tables in v0.2.5.
- An end-to-end plan for connecting learning, trust and principles is in `src/rnd/v0.2.4/2026.11.28-learning-loop-end-to-end-plan.md`.

**Reuse and code health**

- **Duplicate-check findings fixed**. The 33 fixes from 16 November merged, and 70 new findings were ruled, with 7 fixes merged.
- **The reuse gate green**. Its refusals went from 404 to 0 across all lanes. All 260 rulings made while the lookup service was down were looked up again.
- **A plan for a second repo**. The code-health method is specified for a second repository in two waves, with Rick's six rulings.

**Platform and operations**

- **Run now for the test VM**. The jobs page's Run now button hands the daily test promotion to a watcher on the host, since a server container cannot run it. The promotion itself was fixed and promoted the VM on 28 November.
- **Guards on unit tests**. Unit tests can no longer reach the real database or a live server. A failed promotion step keeps its output.
- **Database safety**. After an unnamed delete removed 1,559 rows, 1,531 were restored from the backup and statement logging was turned on.
- **Housekeeping**. Lupin's session files moved to their own folder. A stranded 24 MB copy of an old mobile build was deleted. A read-only login check stops a failed login being read as a plan limit.

**The full pyramid**

All 15 rows of the merge pyramid passed on 29 November. Unit gave 50,129 passed, cosa 11,698, TypeScript 6,980, e2e half A 582, half B 613 and integration 496, with coverage at 100%.
