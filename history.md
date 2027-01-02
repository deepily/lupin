# Lupin Project History

**Archives**: [history/README.md](history/README.md) is the index.

**Last archived**: 2026-12-31, entries 11-17 to 12-06, by Krishna.

> ⚠️ **This line records PROVENANCE, not health — do not read it as a status.** It says when the file was last archived, not how big it is now. The previous header asserted *"✅ HEALTHY at ~7.9k tokens (31% of 25k)"*; six days later the file was **21.0k — past the 19k CRITICAL threshold** — and the header still said 31%, because nothing re-derives a stamp. **On 2026-07-27 that stale figure was quoted into a commit message as a health claim in the same command that measured the real number.** Same defect as a calibration stamp standing in for its instrument.
>
> **Measure it, never quote this line**: `python3 -c "import io;n=len(io.open('history.md',encoding='utf-8').read());print(f'{n/4/1000:.1f}k tokens')"` · thresholds **17k WARNING · 19k CRITICAL · 25k limit**.

## 2026.12.31 to 2027.01.02 - Session abe58b77 (Cheech 🌿, manager; crew Krishna, Tiffany, John; Rio, Sam, Chloé, Maya and another Krishna released) | Reuse experiment: six pairs of builds done, more running all weekend

On wip-v0.2.6-2026.12.06-dev-to-test-integrations, then wip-v0.2.8-2026.12.31-kernel-phase-1-integration. Test counts are in the merge commits and store rows.
- **Experiment (rows c9000a20 and 227e3b4a):** one fixed task, built from zero on the test VM. One kind has no reuse tools; the other has the tools and a crew. Six builds of each kind are counted, and a seventh pair (pair 6) is built. All passed 24 of 24 scored tests.
- **Early result:** clear repeats by a blind reader are 1.7 per 100 functions without the tools and 0.4 with them. The automatic judge points the other way, 3.8 against 5.6. The mean cost to the first full pass is 4.0 against 102.5 million tokens. Counts are small, so this is a lead.
- **Runner:** the test VM works through a list of builds by itself (`975eb80c8`). Pairs run until Sunday 3 January, 21:00 EST (row 99fd0631).
- **Pairs only:** a crew-only kind was added without a plain question to Rick (`b7ef73334`). Rick had its first build stopped and took it out of the series.
- **Harness:** the task is now notifications plus a job queue (`700deba3b`). Start trees hold no trace of the original client (`a6b2d7b31`). Reuse tools get their key from a proxy (`9bdf7e9dc`).
- **Times in Rick's format** on the web pages, job cards and server texts (`1e60f4bfe`, `b59f05836`, `9029a32aa`).
- **Test VM restart:** a cloud schedule stops it every Friday at 23:00. After a start, two firewall rules for the builder account have to be put back.
- **Next:** count pairs 6 onward. Four reviewed harness changes wait in `refs/archive/2027-01-01/` until the series ends (rows 7120a554, 08298ff8, e0ba350c, 935118b1).
- Files: history.md, TODO.md; the merge commits above.

## 2026.12.31 to 2027.01.01 - Session c0fd7c97 (Mr. Radio 🦉, manager; crew Tiberius, Clayton, Maya, Rachel, all released with mementos) | v0.2.6 released; explainer editor built; two-voice video public

On wip-v0.2.6-2026.12.06-dev-to-test-integrations until the release, then wip-v0.2.8-2026.12.31-kernel-phase-1-integration. Test counts are in the merge commits and store rows.
- **Release:** v0.2.6 merged to main and tagged (PR 27, `4d72d31d1`). Main was merged back with no content change (`abad8f014`).
- **Explainer editor (row 3a215430, closed by Rick):** one tab per scene, with editable sentences, speakers and pauses. Scenes can be moved, unsent changes play at once, and only changed scenes are redrawn (`e29332427` to `fc6c6ffb5`). Post-game: `src/docs/post-games/v0.2.8/2027.01.01-explainer-editor-crew-day-post-game.md`.
- **Videos:** four are public on Google Drive under descriptive names (`8ff858097`). The README links the two-voice "Your PR is a postmortem" (`9b5fa323f`).
- **Test VM:** six jobs name Opus 5.5, because 5.6 is not found there (`94efa7c34`). Last promoted at `3264182d0`.
- **agy:** no Lupin call updates it any more, and 1.6.6 and 1.6.7 are accepted for pictures (`5fb1bd7ab`).
- **Reuse lookups:** the older kernel lookups are complete. A lookup now waits for room under its token ceiling instead of coming back incomplete (`766517ba0`).
- **Next:** the live test of starting an explainer by voice (row 1199039d). After the weekend's builds comes the first Run now of the workbench sync (row 603954f4).

## 2026.12.31 (night of 30 to 31 Dec) - Session abe58b77 (Cheech 🌿, manager; crew Rio, Sam, Tiffany, Krishna, Chloé) | CJ Flow harness job merged, watcher and job not yet installed on the VM

On wip-v0.2.6-2026.12.06-dev-to-test-integrations, six merges after 3a3094613. Each had a reviewer's Merge; test counts are in the merge commits.
- **Harness as a CJ Flow job (P0 a38f4c8b):** the VM watcher that starts and stops runs merged (f66e5fdcd), with its reuse lines (bf9bb942b).
- **Queue job:** it starts, follows and cancels a harness run (4f26af3bb).
- **Not installed:** without the watcher on the VM the job fails with "no watcher is answering".
- **Control build (row c9000a20):** the first run stopped after three minutes. A seat now trusts its own tree and a new seat gets time to register (3af4f6d9f).
- **Reuse:** 24 duplicate-check verdicts, 22 distinct and 2 extend (d304f87f7); one git helper and one explainer check sequence (c63fdb824, rows 61dc5266 and 2d9837a1).

## 2026.12.30 - Session c0fd7c97 (Mr. Radio 🦉, manager; crew Tiberius, Clayton, María, Maya, Rachel, all released with mementos) | First explainer video approved; three promotions to the test VM; two model tiers moved to 5.6

On wip-v0.2.6-2026.12.06-dev-to-test-integrations. Test counts are in the merge commits and store rows.
- **Models:** spawned workers and SWE team on Sonnet 5.6 (`088aba2ab`), managers on Opus 5.6 (`9ef9eeb49`).
- **Configuration:** a block's own value now beats `[default]` (`93c5b36f5`); `kernel gate reader = acts` for the test VM (`e1b85489a`).
- **Test VM:** promoted three times, last at `b58224743`. It accepts agy 1.6.6, whose login now works in scheduled jobs (`84995a3f5`). Builds there turn the cloud model server on and off themselves (`b58224743`).
- **Process explainer:** Rick approved the first video, read by Mr. Radio, now the default narrator (`f60a96784`). The page plays the narrated version, voicing progress is one line, and explainers can draw Lupin's own code (`504162894`). Post-game: `src/docs/post-games/v0.2.6/2026.12.30-process-explainer-build-post-game.md`.
- **Queue:** waiting demo jobs survive a restart, cleared jobs stay cleared, and a slow database no longer stalls the server (`b02e20657`, `39f9d38d2`, `aa417e15a`).
- **Guards:** a test run that changes the shared git hooks folder fails (`446f7d113`). Preflight names schedule lines whose job does not exist (`bfa2459c3`). The arbiter stops repeating answered waits (`7d7b6c505`, `63807e28b`).
- **Workbench sync:** runs only on Run now, no schedule (`ddd287dce`). Its first Run now has not been tried yet.
- **Next:** full 15-row pyramid overnight, after Cheech's queue work merges and the evening push and backup (row bb6aa4c9).
- Files: the merge commits above; history.md, TODO.md.

## 2026.12.30 - Session abe58b77 (Cheech 🌿, manager; crew Rio, Sam, Tiffany, Krishna, Chloé) | First reuse control build set up on the test VM; half of its CJ Flow job merged

On wip-v0.2.6-2026.12.06-dev-to-test-integrations. The evening's code and wiki merges had a reviewer's Merge. Nothing was pushed.
- **Control build (row c9000a20):** Rick approved one unscored overnight run without reuse tools on the test VM. The VM first makes the list of tests that already fail (six full unit runs, about 50 minutes each), then starts `pilot-20261230-a` itself. A timer is to stop it at 10:00 EST on 31 December. It had not started when this was written.
- **Harness as a CJ Flow job (P0 a38f4c8b):** design 321eeaf72. Merged: clean stop dff851986, token counting 737938007 and b5199f2cf, status file ef0c02f5c, queue lane 947a2a981. The other four steps wait for three choices from Rick.
- **Seven unit tests went red** with the clean stop and the queue lane. Only chosen test files and the census guards had been run on them. Fixed in 0702dfcc7; whole unit tier on df89a456a: 57663 passed, none failed.
- **Small rows:** 16 P5 rows closed, 13 done and 3 dropped. Three follow-up clean-ups wait for Rick's approval.
- **Job health:** the io/tmp sweep alarm was false after a clock correction; check fixed in 7fc448c76.

## 2026.12.21 - Session e6841b0b (Mr. Radio 🦉, manager; crew Rachel, Maya, Rio, chloe) | Process explainer build merged; first video preview approved

- The first six build phases and the architecture diagrams are merged to the working branch. Tip is bf5f16807, census guards 2744 passed.
- Stills now reach the judge (45b4d1600). The dev server runs image 1.1.10-candidate with agy 1.6.1 (bf1bf55eb).
- Rick approved preview `bb0f` at about 20:55 EST and began narrating; gate row 7c0cc2d5 stays open for the narration, speaking rate and pin. Open: bug b5a87df0 (repeated "Drawing scene" line), dev container Claude login signed out. Nothing pushed.

## 2026.12.18 - Session e4b48fb6 (Mr. Radio 🦉, solo, skeleton crew) | Kernel P0 landed on the test VM, tree-sitter installed on both servers

- Row 7bed3c0a: `kernel gate box enabled = true` in `src/conf/lupin-app.ini`, committed d62c6ede2 and deployed to the test VM by hand at Rick's word, skipping promotion. The commit also carries Rick's `cron job test-promotion enabled = false`.
- Row bfd880ab: `tree-sitter` 0.26.1 and `tree-sitter-bash` 0.25.1 installed in both `.venv` environments (dev 3.13.7, VM 3.10.12); pins added to `src/cosa/requirements.txt`, committed 802fc941a.
- Left open: row ed39d570, `kernel gate reader = observe`, held for Rick's approval. Nothing pushed.

## 2026.12.17 - Session a030b3aa (Mr. Radio 🦉, manager; in-session helpers only, skeleton crew from about 18:40) | Process explainer planned and half built, live-session takeover closed

On wip-v0.2.6-2026.12.06-dev-to-test-integrations. Every merge had a reviewer's Merge. Nothing was pushed.
- **Process explainer to video (P0 9993fe2e):** Rick's design documents became the plan `src/rnd/v0.2.6/2026.12.17-process-explainer-to-video/2026.12.17-implementation-plan.md`, with 13 rulings. Rick approved the 47 rows.
  - Merged: the scene file, the first two timing steps, and the fact check with its outside judge (b3eec2b04).
  - The judge passed its measured run on gemini-4-neon-high (row 6d633ce9). It refused each of the 10 planted faults in 3 of 3 runs, and passed the clean file 3 of 3.
  - Built and reviewed, not merged: the recorder and join fixes, timing and the preview job, combined at WIP pin `refs/keep/mr-radio/2026-12-17/explainer-combined-wip` (a8461bacc). Its merge checks found two census reds, fixed in that WIP; reuse outcome lines still owed. Viewer page fixed at pin explainer-viewer (f0ce6060f).
  - Rick signed AGY in on the dev server; a call answers from inside it (row 535d4c39). Recreate and rebuild checks owed on c0a63383.
- **Live-session takeover (row 9c47e766, closed):** merged 57b70498c; real-browser tests 649ee664c, 4 of 4 on `:8000`.
- **AGY inbox listener (row 134d270f, closed):** owned by claude.code@lupin.deepily.ai, 5883ea564. A probe from another account was refused with 4005.
- **Test server:** `lupin-rest-test` recreated while idle, so it matches compose (row c36bf11c).
- **Memento sweep:** 6 from 16 Dec digested (the demo builder and gallery seats), 8 trashed, 21 kept for seats active today. Lesson carried: on 16 Dec, `fetch_similar` failed when calls ran side by side; tonight two side-by-side calls both answered.
- **Leftover worktrees merged (Rick's order, evening):** the combined explainer c2a201c97 (40 commits), the viewer eb42ef192 and Maria's skill corrections 893ad884a. Each passed the working-branch checks; all pushed. The viewer's browser test passed 8 of 8 on `:8000` (ts-cb43b9ac); six step rows closed. Clayton's 5-week-old tree deleted on Rick's word; its two drafts were already on the branch.
- **No helper agents as workers:** Rick ruled that every builder and reviewer is a spawned Claude Code seat. The last in-session reviewer was stopped, and Mr. Radio did the review.
- **Rick's documents filed** 1ee7040d8: the third take of the build plan and the PR postmortem explainer sit under 9993fe2e. The architecture-diagrams addendum sits under new row a71c0ab3, and the pictures in `src/docs/wiki/capabilities/process-explainer/`.
- **Open:** chart notes, the narrate run and the gallery; the skill; then Rick approves the first video. Architecture diagrams (a71c0ab3) wait for Rick's P0.

## 2026.12.17 - Session 27704a69 (Cheech 🌿, manager; crew Rio, Chloé, Sam) | The reuse pilot's seat account works on the test VM

On wip-v0.2.6-2026.12.06-dev-to-test-integrations. Every merge had Chloé's verdict of Merge. Nothing was pushed.
- **Seat account on the VM (rows 69ac92fb, 98bc8f2e, both closed):** the harness now starts its seats as `lupin-seat`, through a root-owned wrapper. Merges: 58594e06c, e6292a5cc, 224592b07, 29c39c29f, 787343fa7.
  - The rights test passed 42 of 42.
  - Both dry run arms passed at 29c39c29f: with the tools all four answered, and without them none did.
  - Seven dry runs found eight faults the unit tests could not see. Among them: a missing `atq`, the closed home, the 0002 umask, the unknown-skill reply.
- **Post-game** ef9e34ffd: `src/docs/post-games/v0.2.6/2026.12.17-reuse-pilot-vm-setup-post-game.md`.
- **Principle learner:** dropped, on Rick's word. The forecast and the judge check are off, and the judge cron job is removed.
- **Mobile wiki (rows 41c7cd98, 4be0e847):** Rick merged f642c16, and the lint re-run is clean.
- **Duplicate check (row fc99cb34):** eight distinct verdicts recorded, on Rick's word.
- **Open:** the first real pilot run (c9000a20) waits for Monday 21 Dec 10:30, because the token budget is nearly spent. Four held duplicate-check rows wait for Rick.
- **Crew:** Rio, Sam and Chloé were reaped with verified mementos.

## 2026.12.16 - Session 290a7310 (Mr. Radio 🦉, manager; crew Clayton, Maya, Tiffany, Krishna, Chloé, María) | Demo videos end to end, guard model check qualified, demo builder planned and building

On wip-v0.2.6-2026.12.06-dev-to-test-integrations. Every merge had a reviewer's Merge; pushed once at Rick's word (26cae136e..aba88220e), nothing pushed since.
- **Demo videos of UI fixes (rows 98243a56, 4aa1c6a2, 9cb4f3d7, 884b9cb5, bd7df530, 051fc232, 7e955d3e, f1216181, 11991cf6):**
  - Recording e7f097443, Narrate 8a14bdb69, retention dd1de4a11, gallery ac7808aab.
  - Caption timing 330f8b6fd, done-card link 1293f2ee1, shared page styling caef8db67, gallery titles and emoji 5ff2c2211.
  - Rick narrated the Refresh fix twice; captions land within 0.5 s.
- **Answer-sheet guard (rows 685a5a35, ffeddf7b, cb2e0c52):** word list f60808bcb, then the meaning judge 45433f89b, c4a6c28e9, 1548c51e3. It qualified on 132 risky (0 passed) and an unseen 40 (0 passed); limit 2 in 56 wrongly held.
- **Kernel settings for María (f32acf5c, 19e4d1b9):** 56620c2ba, a67cc865a, 39ce1c366; on the test VM after the 19:00 promotion. Promotion check becf7faed.
- **Demo builder (P0 row 06fe81cf):** plan `src/rnd/v0.2.6/2026.12.16-demo-builder-agent-plan.md` (1662f43bc); 7 slices approved; slices 1, 2, 3, 6 built and in review tonight.
- **Demo builder slices at close:** slice 6 seed merged 72cfd1578. Slice 1 fc7793c20 and slice 3 6e6681f5f wait for review; slice 2 481315435 came back for fixes (write guard misses admin routes, `io/tmp/2026.12.16-481315435-demo-replay-verdict.md`).
- **Gallery P0 (11991cf6) not closed:** `:8000` runs ts-6770816c and ts-62488736 fail one test at the 🎙️ check. The likely cause is a test account that is not an admin there.
- **Unmerged seat commits sit on detached heads:** slices 1, 2 and 3 above. A guard stops sessions from naming branches, so the shas live on the rows and in the mementos.
- **Open:** stale `:7999` after a merge (bug d23902f5, waits on Rick); stuck reuse lookups (Cheech's 0ed5cd20); answer-sheet chase 17 Dec 10:30.
- **Crew:** all six seats reaped with verified mementos in `io/mementos/`.
- **Memento sweep:** 40 digested from two days, 244 trashed, 20 kept as tomorrow's seeds.
  - Run reuse lookups one at a time; `fetch_similar` fails when calls run in parallel.
  - The guard judge varies run to run; the two-call rule is what stopped false matches on nm-054 and nm-092.
  - Doc-lint checks no files under `src/rnd`, so sentence length there needs a hand check.

## 2026.12.15 - Session 82fb2ba5 (Cheech 🌿, build manager; crew Sam, Rio, Pocholo, all reaped with verified mementos) | Wiki roll-ups, Rick's reuse-experiment rulings folded into the plan, test VM harness design

On wip-v0.2.6-2026.12.06-dev-to-test-integrations. Every merge had a reviewer's Merge and a census run on the merged tree.
- **Wiki roll-ups (7 rows):** 17 pages and 1 new page, lint 36 to 0, merged as 1508d1b7f, reviewed by Mr Radio.
- **Reuse experiment, plan section 13.11 (row c9000a20):** Rick answered all six questions on 15 Dec, verbatim on the row. The pilot pair is a throwaway, run side by side with the control first. Runs go on the test VM with a fleet cap of 12. The answer sheet answers the review's asks, guard and audit stay light, and arms 3 and 4 are extra numbers only.
- **Unsettled asks (20:58):** push, delete and spend get an automatic no; every other ask returns its recommendation and still cards Rick, without blocking.
- **Plan revision:** Sam's three commits, Rio Fix, Fix, Merge, merged as 81e897a9a; census 2,675 passed.
- **The test VM harness design (row dd3ed172):** plan section 7.4.2, the pilot phase's first revised step. Pocholo said Fix (15), then Merge. Merged as 65e46bce6; census 2,675 passed. Four questions for Rick wait for the 16 Dec 10:30 chase.
- **The scored-pairs and scoring phases:** un-parked on Rick's cards, now waiting on the pilot phase.
- **Principle learner:** open-ended answers held until sampled (Rick); Rio's sample of 20 of 135 is in `io/write-ups/online-preference-learning/`; ruling waits for the morning (row cd844af2).
- **Duplicate checks of 14 and 15 Dec:** every function ruled distinct, closed.
- **Wording rule (Rick):** say "yes/no/neither questions", never "yes-or-no".

## 2026.12.15 - Session 0b5141ef (Mr. Radio 📻, manager; crew Tiffany, Krishna, Rio, Clayton, Chloé, Maya, John, all reaped with verified mementos) | Demo video prototype, five file-browser roots removed, two E2E tests fixed, answer sheet built

On wip-v0.2.6-2026.12.06-dev-to-test-integrations. Every merge had a reviewer's Merge. Pushed once, at Rick's word, 7132edfaf..40dac8fb6; nothing pushed since.
- **Demo video of a UI fix (rows 38be8b2b, 08a8aa8e):** Playwright records through the :8000 submit (75662456d). A composer voices, captions and joins it (51c40c02b). Post-game in three pages under `src/docs/post-games/v0.2.6/` (40dac8fb6). A long explainer podcast was made. Tomorrow's decision on how Lupin takes it up is row 98243a56 (P0, parked to 16 Dec 10:30).
- **Five file-browser roots removed (row a46db438, P0):** a298e5a43. After the :7999 bounce, each of the five answers 400 and lupin/README.md answers 200.
- **E2E tests that failed when run alone:** scroll-keep (e603f317a, row 92247388) and keep-place (32c6977b9, row 9b1e57c0). Each passed alone and in a full e2e_b (615 passed, 2 skipped).
- **Expired queued card (row bd7f0fd7):** 92361b7e0; TypeScript tier 7,235 passed, 0 failed, 100% coverage.
- **Interactive flag (row ae40d7a0):** 7ec4aad33, plus its reuse line 24a91fd1e.
- **Answer sheet, fleet-first (row cb2e0c52):** merged as c7f19df9a after John's Merge. Nothing auto-answers from entries until the judge passes 60 near misses. It follows Rick's 15 Dec ruling. Push, delete and spend get a no. Every other unsettled ask returns its recommendation, with a card that does not block. 121 near-miss cases are drafted in `io/answer-sheet/` for Rick's spot-check.
- **Waiting on Rick:** held rows 7e02303e and f706b3af; crontab row cdf9619a and workbench row 603954f4; the near-miss spot-check.

## 2026.12.13 - Session 637c4b84 (Cheech 🌿, build manager; crew Rio, Krishna, María, Tiffany, John, Maya, Rachel, Clayton, all reaped with verified mementos) | Reuse harness build merged through its ninth step, 20 wiki roll-ups, principle-learner first step

On wip-v0.2.6-2026.12.06-dev-to-test-integrations, ending at 9cf63362a. Not pushed. Every merge had a separate reviewer's Merge.
- **Reuse harness, first nine build steps (plan section 13.10):** Rio's lane 256a639a3, Krishna's 1482e400a, María's ef57bc159, Rio's crew-seat lane 9cf63362a. Census 2,656 passed, 0 failed, on the final tree.
- **Census red after María's lane:** two lanes, each green alone, gave 13 errors together. Rio fixed it in 840e26aba (John: Merge).
- **Quiet-stop bug in the crew-seat lane:** only a ready commit reset the count, so a working seat could end the run. Rachel found it; Rio fixed it in 9ccfe70bc with a test that fails without it.
- **Wiki roll-ups:** 20 rows merged as a5fcf5bbf (María and Tiffany; Clayton: Merge); census 2,664 passed.
- **Principle-learner re-evaluation, first step (row d3210b76):** report at `io/write-ups/online-preference-learning/2026.12.13-principle-reeval-step-1/report.md`. Three gap rows filed; the row waits on Rick.
- **Duplicate checks e3fb8857 and 2760da60:** all six functions distinct; closed.
- **Open before a live run:** a real seat lacks the notify key, and a last slice can cross a weekend. The skeleton-crew checks and a live check are still to do; run-copy unit failures are row 1b3c4547.
- **Waiting on Rick:** the six section 13.11 questions, which gate the remaining build steps, and the old-answers ruling (row 9e69ec44). Also approvals 008b3608, 9b732983, 32159675, 1b3c4547, 905d1451, and the 21 rulings (row 87bb2c6c). Next ask 14 December at 10:30.

## 2026.12.12 - Session 7722ee7b (Cheech 🌿, build manager; crew Clayton, Krishna, John, all reaped with mementos) | Reuse experiment: build plan round 4 and the four-arm design

On wip-v0.2.6-2026.12.06-dev-to-test-integrations, last merge 83b557f0b. Not pushed. John reviewed every merge below.
- **Build plan, round 4 (row c9000a20):** Clayton folded in Rick's rulings of the day and left no open questions. Merged as 61584c3b7 and 82e74b09c; census 2,638 passed. It is still a draft, not frozen.
- **Four-arm design (row c9000a20):** Krishna wrote section 13 of the remediation plan, with 14 build steps. Merged as 83b557f0b; census 2,638 passed.
- **Logout test line:** the old lookup matched two buttons and could not pass. John showed in Playwright that `.last` clicks the right one, against a stubbed server only.
- **Build tickets:** the first nine build steps are filed as four rows (a77992d2, 76fb5bce, a7fec896, d8f89100). All four wait for Rick's approval, so nothing is built.
- **Not merged:** a reviewed wording fix, 3f7960530, pinned at `refs/keep/cheech/four-arm-wording-3f7960530`. Auto mode refused the merge command, and it was not retried. It goes in with Rick's answers.
- **Waiting on Rick:** the design questions timed out at 17:13, 18:07 and 19:43. Next ask is 14 December at 10:30.
- **Also:** reviewed Mr. Radio's changes, and wrote the joint status report and podcast for 11 December.
- **Learned:** the spawner cuts a crew's trees from the main checkout's head, not from the run's own code. Krishna and John each confirmed it by trial.

## 2026.12.12 - Session ee4da420 (Mr. Radio 🦉, build manager, solo under skeleton crew) | Honest delivery answers, VM restart warning, workbench sync clean

On wip-v0.2.6-2026.12.06-dev-to-test-integrations, ending at 016e707bc. Not pushed. Cheech reviewed every change.
- **Lost messages (row 1c564278, done):** a message that its seat or inbox will not get is now answered and saved as not received. The answer gives the reason. Merged as 016e707bc; census 2,638 passed; six cases checked against the live :7999. Missed messages are reported, not re-sent.
- **VM restart warning (row ef5023d9, done):** a promotion warns the VM's seats two minutes before the restart (e460e3397). At 19:00 the one running Claude seat was warned 2 minutes 15 seconds ahead. With a mock job running on the VM, the same decision step deferred. The agy planner gets no such warning (row a4a78144).
- **Suspended kernel settings check (row 8ecf09da, done):** a deploy warns instead of calling the settings complete (b8c01c281).
- **Typed-reply scoring (row 0be42b6f, done):** Rio's script with Rachel's corrections (d1a9e11be). Guessing the kind of reply hits 54 of 138; always guessing "question" hits 74.
- **Workbench P0 (row 603954f4, open):** the sync now finds its programs (06e88b3e3), but the 13:15 hand sync failed on agy 1.5.30. After the 16:03 promotion a hand sync finished clean at 16:49: 15,319 entries, none without a purpose line. The automatic sync is still off.
- **Blocked on Rick:** he installs the workbench sync's cron lines and switches the job on. Row e2b47d41 still asks whether to stop the VM's agy updating itself. He renewed this host's gcloud login at about 16:01, after it expired near 13:30.
- **Kernel reuse plan (row b6f06600, done):** María fixed the docstrings directly, so the planned batches never ran. Lint in a clean clone: 1,135 findings at 8d9aea8, 0 at the tip c760920. The builder's commit gate has run since 6 December.
- **Filed (row a4a78144):** the VM's agy planner gets no restart warning. Its inbox listener has quit for good 9 times since 4 December.
- **Learned:** the workbench refresh runs the main copy's code, so a fix must be promoted before a sync can use it.

## 2026.12.11 - Session 1f8e7ed9 (Cheech 🌿, build manager; crew Krishna, Tiffany, Sam, Maya; Maya, Sam and Tiffany reaped with verified mementos) | Reuse experiment host items, run-server database fix, login-page fixes, self-closing stale-vector row

On wip-v0.2.6-2026.12.06-dev-to-test-integrations. Every merge below had Tiffany's Merge.
- **Reuse experiment host items (row 9dea47c7, done):** the run's tree holds the host pages. Login lands on Notifications in the run copy only (Rick's ruling). A host-only check now exists, and the freeze refuses a redirect setting with either separator. Merged as d1b26562d. Live host check 15 of 15 on d5c722050.
- **Run server could not reach its database (row 5e3c1524, done):** Postgres listens only on host loopback, so the run container joins lupin-dev-network (Sam, add4da6ef).
- **Login pages (Sam, d5c722050):** the pages' own form checks now show (`novalidate`). requireAuth passes `?redirect=`, and the "[object Object]" error is fixed. The :8000 run ts-a36d7dd8 passed 74 of 74 auth end-to-end tests.
- **Stale-vector row (row d2b2df05):** closes itself as dropped when the set is fresh, and goes straight onto the board (Krishna, ed51294f6). Coverage result still owed.
- **Also merged:** Maya's wiki roll-up for ten packages (656739102) and her wiki re-pin (a42976af1). Her live-check prep gives both arms one MCP config (a944775d0). Rick's fleet cap 8 to 9 is committed (d4fe5c475).
- **Waiting on Rick, 12 Dec 10:30 (row c9000a20):** which tool server experiment sessions use, since they reach live :7999 with every tool. Whether the "without" arm loses record_search. The three round-3 questions.
- **Learned:** a test that checks only the URL hid a regression that `novalidate` exposed; Tiffany caught it by typing a bad email.

## 2026.12.11 - Session dc98aebc (Mr. Radio 🦉, build manager; crew Pocholo, Rio, Rachel, all reaped with verified mementos) | VM ticket 320 promoted, workbench search and agy 1.5.29, second all-clear

On wip-v0.2.6-2026.12.06-dev-to-test-integrations, ending at f917ede97. Not pushed.
- **VM ticket 320, kernel gate unreachable decision (dev row c6d5e747, done):** baseline deny, development allow (6ee2733b0). A hand promotion on Rick's yes put the VM on 65240ce2ab4e; maria@test-vm confirmed the lines and closed her rows.
- **Workbench P0 (row 603954f4):** search crash fixed (cc2887ebd); agy 1.5.29 accepted from a real VM capture (41a3f35f4). Rachel approved the merge; census 2,639 passed. Still owed: the VM search proof and the first live sync, after the 12 Dec 10:00 promotion.
- **Second all-clear (row 1e539ec6):** after a restart, a second "back up" message goes only to the seats that missed the first (eaea53130, wiki re-pins f917ede97). Rachel approved the merge; census 2,639 passed at f917ede97. 8d5acafbe (two stale lines) is unreviewed, pinned at refs/keep/mr-radio/2026-12-11/pocholo-stale-lines.
- **Typed-reply scoring (row 0be42b6f):** Rio scored 0 of 23 question pairs (provisional). Rachel asked for changes: the judge's rule is stricter than "same thing asked". Rio is re-spun on 12 Dec.
- **Held for Rick:** e2b47d41 (the VM's agy updates itself; recommend pinning it), 7af5a517 (false alarm from the first promotion attempt, to drop).
- **Learned:** run a hand promotion through cron-job.sh, never the bare module, which lacks the GCP project id. The hourly make-up runs check only for a clean run in the last 24 hours, not for a newer tip.

## 2026.12.08 - Session 1b054b95 (Mr. Radio 🦉, build manager; crew Rio and Maya, reaped with verified mementos) | VM deploy auto-installs, daily dev-to-VM message test, red tests fixed, VM ticket help line

On wip-v0.2.6-2026.12.06-dev-to-test-integrations, ending at 77548653f. Not pushed.
- **VM deploys auto-install the agent SDK and Node packages (row 65cf5aec, done):** Rio's chain, merged as 5e4aec579. Census 2,633 passed, 0 failed.
- **Daily dev-to-VM message test (0788733b, done):** Rio's check sends a DM to a made-up name on the VM. The refusal must come back within 5 minutes, or Rick is alerted. Merged as e27771f2f, and the real run passed. Shipped switched off; Rick installs the cron line and switches it on.
- **Four red unit tests fixed (fb184c29, done):** Maya's fixes, plus the venv declaration for the cron lines test, merged as 2d3b6d8ea. The full unit tier at 77548653f gave 52,756 passed, 0 failed.
- **VM ticket 45a69c88 (dev copy 4a531ad1, done):** the help text for the memento check now says why the setting is false. Merged as 77548653f; it reaches the VM at the 9 Dec 10:00 promotion.
- **VM Run now (6136f517, done):** stays hidden on the VM, by Rick's choice.
- **Still open:** Row c2eb0a11 asks whether a VM switch flip survives a deploy, read at the 9 Dec 10:00 promotion. Row a6d74da7 waits for the first live close made on the VM first. Row b6f06600 is chased on 9 Dec at 10:30.
- **Ruling:** fixing red tests on the working branch is the manager's call and needs no approval from Rick (saved to memory).

## 2026.12.07 - Session 2d81425b (Mr. Radio 🦉, build manager; crew Rio, Rachel, John, mementos on disk) | Dev-to-VM messages through the rollout, VM code-health jobs, VM switch flips, notification UI cleanup

On wip-v0.2.6-2026.12.06-dev-to-test-integrations. VM ends the night on 11b0fe9fc (John, 22:30: SDK 0.2.190, lists dev as a remote host, memento check false).
- **Dev-to-VM messages (row 3529bce2, P0):** the relay (c75232673), its fixes, its schedule and the rollout of remote host names (46a07fee8) are merged. Relay switch-on and Rio's maria@test-vm live check were still open at checkpoint.
- **Per-server switches (4cd01b02, done):** the VM runs only the builder's code-health jobs (f2c788b65).
- **VM panel flips (c2eb0a11):** a flip survives a deploy (f4df6baa7, 13a57b79a). Its write-back then made the post-deploy preflight refuse every promotion. Rick turned both test flips off, and John's fix 38c8f8158 is unmerged for review.
- **Builder settings (2f1c159e):** mount, start commit, audit key and call-log mount (98d34008b); scheduled jobs use cron-job.sh's Python (08963791b). First runs to check: 05:30 and 05:47 tomorrow.
- **SDK to 0.2.190 (edc170f4):** merged (510979860); Rick installed it on dev and the VM by hand.
- **Notification UI (f6dcd978, b18f4a2b, 06da3b65):** smart gist button and click-to-rename removed from both clients; drag bar merged with its test rewritten (9c631d31d).
- **Memento check off (7b9e8fba, done):** value false (9b5e2cefc); the longer help text broke the kernel's settings check, so the old line came back (11b0fe9fc). Rick's sentence must first land in unified-headless-wrapper's t15 spec.
- **Filed for John:** hand steps into the deploy and preflights (65cf5aec), VM Run now has no host watcher (6136f517).

## 2026.12.07 - Session 19288caf (Cheech 🌿, build manager; crew Krishna, Tiffany, Tiberius, Sam, Chloé, all reaped with verified mementos) | Model tiers finished, judge adopted, Jev ledger repaired, experiment wording

On wip-v0.2.6-2026.12.06-dev-to-test-integrations.
- **Model tiers (row e569ab55):**
  - The hard-coded model-id sweep finished with the ratchet at 0 (5c5cd0a0c).
  - Self-respin model report (d7e4dbddf).
  - Spawner and config reader reuse the resolver (f1f663734).
  - Labeller and chained deep research model keys fixed (264a15ef1).
  - Reuse review moved to `src/rnd/v0.2.6/` (c2026f9fa).
- **Test-run costs:** Groq's `ConfirmationDialogue` removed, and the test server guarded from OpenAI (fbaed2e75).
- **Answer judge:**
  - Three blind readers built the 160-pair gold set.
  - Rick walked through the 23 misses, and the judge was adopted for yes answers at a post-hoc 0.85.
  - Stance fix and counted prior (65d011d25).
  - Krishna's retrospective re-score report (io/write-ups/…/2026.12.07-retrospective-rescore/report.md). A bare yes beats all three model arms on complete action.
- **Jev ledger:**
  - Limits put back, then corrected (a71d68538, 45129f217, 6fea262a0, now 3.33B).
  - Rick recorded 1,691,051,674 unledgered tokens by hand.
  - A live lookup with no pack size now refuses (be4acfcac).
- **Code health:**
  - Onboarding rehearsal fixes (0760c8a4a).
  - Duplicate-check carry fix (ce720cefa).
  - Onboarder commit-time check and offboard, with the offboard name guard (264a15ef1, d79ca0ba6).
  - Mobile shadow-audit step closed (fd22ab701).
- **Reuse:**
  - Rulings on 10 duplicate-check rows (4c24b32ac, 507fd228b).
  - The gate skips unindexed rulings (809819eea).
  - Five global shadow-audit keys removed (b99903a3a).
- **Wiki:** 30 rollup rows across six batches (bb0438f25 … e91ed1b7e).
- **Reuse experiment:**
  - The build-task wording follows the legacy notifications client (264a15ef1).
  - Dart candidate-stage plan, and the confirmation-run results page marked final (809819eea).
- **Files:** src/cosa/utils/model_spec.py, src/lupin_mcp/ (reuse_tools, reuse_outcome, session_spawner, duplicate_check_daily), src/cosa/agents/ (prediction_engine, deep_research, chained), src/conf/lupin-app*.ini, src/docs/wiki/capabilities/*, src/rnd/v0.2.6/*, and the matching tests.
