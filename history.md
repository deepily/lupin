# Lupin Project History

**Archives**: [history/README.md](history/README.md) is the index.

**Last archived**: 2026-11-29, entries 10-26 to 11-16, by Mr. Radio.

> ⚠️ **This line records PROVENANCE, not health — do not read it as a status.** It says when the file was last archived, not how big it is now. The previous header asserted *"✅ HEALTHY at ~7.9k tokens (31% of 25k)"*; six days later the file was **21.0k — past the 19k CRITICAL threshold** — and the header still said 31%, because nothing re-derives a stamp. **On 2026-07-27 that stale figure was quoted into a commit message as a health claim in the same command that measured the real number.** Same defect as a calibration stamp standing in for its instrument.
>
> **Measure it, never quote this line**: `python3 -c "import io;n=len(io.open('history.md',encoding='utf-8').read());print(f'{n/4/1000:.1f}k tokens')"` · thresholds **17k WARNING · 19k CRITICAL · 25k limit**.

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

## 2026.12.06 (evening) - Session c7ed636d (Cheech 🌿, build manager; crew Krishna, Tiffany) | v0.2.5 released; model tiers built, landed and being swept

On wip-v0.2.6-2026.12.06-dev-to-test-integrations.
- PR #26 merged by Rick; v0.2.5 tagged and released on main's merge commit; the v0.2.6 branch tracks origin.
- README Version history brought up to v0.2.5 (`1330ba639`).
- Tickets filed for Tiffany (lupin-mobile) and María (planning-is-prompting): build their PRs, then cut v0.2.6 branches.
- Token spend measured from 7 days of transcripts. Opus managers cost about $116 a day at list price; Sonnet workers cost $1,047 for the week. Cache reads are about 70% of cost. The Groq and OpenAI question moved to its own morning decision row (466254fd).
- Model tiers, first part (row e569ab55), reviewed by Krishna:
  - `model tier haiku|sonnet|opus|fable` keys; every agent and spawn role names a tier; spawned managers explicit on Opus (`38a52b170`).
  - Resolver `cosa.utils.model_spec`, tier-aware config loader and spawner, ratchet census guard on hard-coded ids (`571aef38a`).
  - Two follow-up fixes for reds that part caused: 8 unit tests with mock config managers (`1e6633fe4`), and the frozen-list census guard (`d1ddb71cd`).
  - Census guards 2,609 passed on `d1ddb71cd`.
- The sweep of the remaining ids started. Batch 1, the non-test files, is Krishna's `b4c9a8d20`. Batch 2, the src/tests files, is Tiffany's `332d328d9`. Both wait in their seat trees for review.
- Rick's skeleton-crew switch off committed alone (`96c184bb0`).
- Files: README.md, VERSION-HISTORY.md, src/conf/lupin-app.ini, src/conf/lupin-app-splainer.ini, src/cosa/utils/model_spec.py, src/cosa/agents/shared/config_loader.py, src/cosa/agents/chained_pipeline_state.py, src/lupin_mcp/session_spawner.py, src/lupin_mcp/cosa_voice_mcp.py, two new census tests and a baseline, and 15 updated test files.

## 2026.12.06 - Session c7ed636d (Cheech 🌿, build manager; skeleton crew, Tiberius reaped with memento) | v0.2.5 release: last fix, coverage at 100%, release notes, PR to main

All on wip-v0.2.5. Rick approved the plan, the highlights and a conditional push go by card.
- Overnight pyramid ts-929b4680 on f5f14bb95: 21,646 passed, 0 failed.
- Coverage gate was inconclusive overnight (exit 2): no test-server coverage of `main.py`, and 7 unit failures in one file.
- Server coverage captured: test container recreated with coverage on, websocket ts-d9282a6d 50/50, verdict ok.
- The 7 failures: `test_approved_job_answer_starts.py` froze its clock at import; more than 900 s after collection every card read as too old.
- Fix (Tiberius, `f03643dbc`): a fresh clock per test, and the 403 raise in `notifications.py` on its own line (Rick approved the app line).
- Fix proven both ways: under a clock aged 1,000 s, the old code fails 7 and the fix passes 30.
- Coverage by sum, no full re-run: last night's data, fresh `notifications.py` data (1,563 tests) and server data. Gate passed at 100.00%.
- Quick gates on the tip passed: typecheck 3, stylelint 43, doclint 1,204, reuse 945. Census guards 2,595 passed.
- Release notes for v0.2.5: README, WHATS-NEW, VERSION-HISTORY (v0.2.4 archived).
- Onboarding guide `src/docs/code-health-onboarding.md` (`33f503654`), also copied to the test VM; hash verified.
- Test promotion watched for Rick: clean in 3m26s; the VM runs `33f503654`.
- Rick's INI changes committed alone: fleet size cap 14 → 3 (`f8aa46bd0`), skeleton crew on (`90575da3a`).
- Next branch, Rick's name: `wip-v0.2.6-2026.12.06-dev-to-test-integrations`.
- Files: history.md, README.md, WHATS-NEW.md, VERSION-HISTORY.md, src/docs/code-health-onboarding.md, src/docs/README.md, src/conf/lupin-app.ini.

## 2026.12.05 - Session c7ed636d (Cheech 🌿, build manager; crew Tiberius, Clayton, Krishna) | Mobile shadow audit built and measured; 51 test-setup failures fixed; branch frozen for the PR to main

All on wip-v0.2.5, landed by cherry-pick of reviewed commits. The PR to main is tomorrow, after tonight's overnight pyramid.
- Shared shadow audit: per-repo settings and switch, a mobile job row, written by onboarding (`de6a2af47`).
- Rick installed the mobile audit cron; its first run audited 4 lookups.
- Mobile reuse measurement: the needs harness reads Dart (`253ba50b5`); the judge accepted 434 of 512 mobile test cases, against Lupin's 502 (`41703ed82..fd22ab701`).
- Old mobile wiki lint removed (`0d73551b1`), leftover mobile constants removed (`dbdf3a522`).
- Mobile shadow-audit limits raised on Rick's word: weekly cap 4 → 100, per-drain tokens 5M → 50M (`d1db760c4`).
- Pyramid ts-4275e50e: 51 failures, all test setup, confirmed fixed by runs ts-b51c649e and ts-4f9aff80.
- Setup fixes: E2E settings reseed, cosa reset stand-in, scopes test host-only (`46bc227f4`, `bc7111208`, `885fcd9a0`).
- Leaked sender rows cleaned, with a proof test (`0d1c0dded..c8666e9fe`).
- Last four: cosa embedding stand-in (`452eaba49`); three E2E tests start with no senders (`0ed04581a..bb7f080d9`).
- Unpark cards: clearing a conversation hides approval cards instead of deleting them (`f71d02122`).
- Reuse fixes from the duplicate check: four rows (`5644e76a6..69847f2a2`); folder-name repo lookup (`7e4db1485`); Markdown waive markers (`b0f864b15`).
- Compose parity exemptions for the Dart test setup (`4a66322c1`); unit stand-in fix (`af83fdc76`).
- Four archived crew branches checked and dropped; seven duplicate-check rows ruled.
- Files: history.md; the rest arrived by cherry-pick of reviewed crew commits.

## 2026.12.04 - Session 0227ceb8 (Mr. Radio 🦉, build manager; crew Arnold, Maya, Pocholo, Rachel, Sam, all reaped with mementos) | AGY-to-Maria bridge live on the test VM; approved-job door finished; fixed promotion times; reuse shortlist gate; kernel sign-in setting

All on wip-v0.2.5, landed by cherry-pick of reviewed commits, not pushed.
- AGY-to-Maria bridge: now part of the repo, with lookup by persona name. It runs on the test VM.
- Test VM promotion: only at 10:00, 13:00, 16:00 and 19:00 (`4ddae9b9f..8cd38a8fd`).
- Test VM fixes: the context tick finds `requests` (`cd456de59`), and `~` key paths resolve (`d1491be07`).
- Deploy test flake: `lupin-vm.sh` stops piping into `gcloud` (`e890c8df1`).
- Token leaks: three scripts stop printing tokens (`b6c5590fa`, `678506715`, `619c5116f`).
- Tester login: preflight checks the VM's saved login (`9608bb7d1`).
- Door timed start pass: `3d2ed1119..52e246e3a`.
- Door tools: `request_job` and `job_request_status` replace `podcast_for_rick` (`2c1fe62b2..5a755def7`, `ba49ed3e0`).
- Door viewer routes: the doc viewer and phone app use them, and the old aliases are gone (`a69ee65a7`, `cf0c0ac3a`).
- Reuse gate: each search line is checked against the real shortlist (`2ae9d25ea..fc9d58ad0`).
- Reuse backfill: 294 older rulings in 36 documents (`81fae0825`, `92229895a`).
- Kernel sign-in setting: added to both settings files (`1fbe59f4a`) and applied on the VM by hand.
- Filed: direct-message paging (row 8b070e4b, parked to 5 Dec) and two context-tick bugs (held).
- Files: history.md; the rest arrived by cherry-pick of reviewed crew commits.

## 2026.12.04 - Session 13e8656d (Cheech 🌿, build manager; crew Tiberius, Krishna, Clayton, María, Chloé and a third author seat, all reaped with mementos) | Code-health packaging and plugin landed; mobile app passes its port 8000 merge checks; shadow audit drain

All on wip-v0.2.5, landed by cherry-pick of reviewed commits (reviewer Merge, range-diff identical, unit and census green).
- Phase 3: onboarding command and the `src/code_health` package (`4d2783c1c..fe487ef88`), and the port 8000 job that runs another repo's merge checks (`5dcd714ba..97842174e`). Dart in the test container (`49f6bdf1f`, `4b787a91b`).
- Phase 4: the five reuse tools in their own server (`b768c36d7..97acde9ad`) and the Claude Code plugin with its follow-ups (`8de50ccb7..aae1b89e3`).
- Mobile app: the shared markdown scope module (`a1349a811`, `99fba16e7`), the index skips test files (`7488550ac`), per-repo reuse settings (`34c4c0ade`, `09136080e`), the start commit `464287f` (`c4b38a1c8`). Port 8000 run `ts-226c148e`: all three checks pass, down from 232 doc findings and 164 missing reuse lines.
- Shadow audit: four limits widened for the weekend (`af91c8d8f`), fair-share order, 60-sample backfill and the inconclusive scoring rule (`314db34c8..70451846e`).
- Also: ten wiki packages (findings 163 to 92), and the arbiter's three age helpers folded to one. Five duplicate-check rows ruled, one fold and 25 distinct (`d24cb6927`, `3ebe483d3`). Green-day gates went from 14 to 7 in the plans (`d39fd60c2`), and a fresh judge sample was drawn.
- Files: history.md, TODO.md; the rest arrived by cherry-pick of reviewed crew commits.

## 2026.12.02 - Session 7dcf31d3 (Cheech 🌿, build manager; crew Rio, Clayton, Chloé, Krishna, John, all reaped with mementos) | Answer judge to 27 of 28 in section A, mobile reuse search, eleven approved fixes

All on wip-v0.2.5, landed by cherry-pick of reviewed commits (reviewer Merge, unit and census green); pushed at closing time.
- Answer judge: the hybrid tagger and judge, then Rick's wait rule in today's judge (e8631f985). His walk-through and lost-catch rulings put section A at 27 of 28; the rubric change for the last three misses waits on review.
- Mobile reuse search: the Dart extractor writes end lines, doc comments count, and a missing repo prefix gets a hint. A tool server on old code refuses to rebuild instead of rolling the index back. The mobile-seat tools step of wave 2 closed.
- Reuse gate: each outcome line needs its own ruling (row 6c8ccfb8). All missing outcome lines were written; the gate passes.
- Approved fixes landed: the green-day rule, the duplicate-check lock, the health-check sawtooth and `notifications.py` at 100%. Also two shared helper modules, and fixes to five tests: stale date, parked-count clock, io-tmp sweep, badge order and mobile cap.
- Duplicate checks of 1 and 2 Dec ruled; the wiki librarian alarm proved false.
- Files: history.md, TODO.md; the rest arrived by cherry-pick of reviewed crew commits.

## 2026.12.02 - Session 6192a4a1 (Mr. Radio 🦉, build manager; crew Arnold, Pocholo, Rachel, María, Maya, Sam, Tiberius, Chloé) | Test VM P0s: operator email, restarts, transcribe 500s, kernel settings, :8000 sign-in; the approved-job door plan's first three phases

All on wip-v0.2.5, landed by cherry-pick of reviewed commits (reviewer Merge, unit and census green); not pushed (Cheech pushes at session end).
- The podcast ask door and the manager-unpark door refuse with 404 no_operator instead of a 500 (row ae386163).
- The VM containers now require LUPIN_DEV_EMAIL (row 5f745612), and the LOOKML-DEBUG block is gone (row 0224e932).
- The VM :7999 restarts were deploys, not crashes. Promotion now runs at most once an hour, counted from the last real deploy.
- The fleet cap and skeleton crew now survive a deploy (1492960a5). Rick then ruled fixed windows at 10, 13, 16 and 19 (row f9a7a31a, planned in Tiberius's memento).
- Transcribe 500s came from a CUDA fault on one Cloud Run instance. It was replaced, and a 200 was confirmed from the VM.
- The audio routes now answer 502 naming the upstream status (row 2521aaeb). The model server exits on a CUDA fault and survives an out-of-memory error (row 19a91f2d).
- The VM's voice registration reads the :7999 block. Preflight blocks a block mismatch or a missing template hook (rows 0b043102, c766af12).
- Both kernel timeout settings landed and are on the VM, where the builders' checker prints 0 faults (row 7df8c9b4).
- The :8000 tester pair signs in. A rebuild re-seeds the accounts and a deploy checks the sign-in (row 114e469a).
- The approved-job door (row 0e0e1dac) had its cascaded plan review, then its docs, its registry and doors, and the first two start steps merged.
- The door's timed start pass is row f318524c, not started.
- Still open: P0 264a6318, because the VM context tick crashes on a venv without requests. The fix is planned on the row.
- Rows a863ee87 and 23d7026f are with Sam. Held rows await Rick's approve click.
- Files: history.md; the rest arrived by cherry-pick of reviewed crew commits.

## 2026.12.01 evening - Session 5fcb7d0a (Cheech 🌿, build manager; crew John, Tiberius, Chloé, Krishna, Rio, María, Maya, Sam, Tiffany, all reaped with mementos) | Urgent speech floor, bare-yes judge rule, WAV upload on the shared core, three reuse refactors

All on wip-v0.2.5, landed by cherry-pick of reviewed commits (range-diff identical, Sam Merge on each); pushed at session end.
- Rick ruled by card that urgent speaks at a low floor through a zero slider (5567a047a, row cca07fd3).
- He ruled that a conditional forecast misses a bare yes only if the condition changes the work (5f5dc45df, row bcaf9569).
- He ruled that the WAV upload adopts the shared behaviour and answers 422 on silence (8b63705b6..8d6e276a0, row d7241909).
- Also landed: the session-topic push sends query parameters (4b2491895, row 091e3cca). One undelivered-reply rule serves three senders (36fd93245, row 25755c00).
- The librarian unit red is fixed in the test (9675b9581, row 442bc973). The conversation query and router helpers are shared (098997c8c and 4f548864a).
- Rio ruled the 16 functions of three 1 Dec duplicate-check rows (12 distinct, 4 extend) and the four follow-ups were built the same night.
- Judge measured on the 153 seen yes pairs, three runs per wording. The reword passes a few more right forecasts (66-68 against 56-65 of 107).
- It catches wrong ones the same (41-42 of 45) and agrees with Rick no better (section A 15-18 against 17). `io/judge-validation/noise-2026-12-01.md`.
- Rick ran the cron install (31 of 31 lines). The 11:17 mobile vector refresh started from cron and was still running at 21:42, capped at 10 jobs an hour.
- :7999 bounced at 21:39 (boot 383) and the client bundle rebuilt, so tonight's server and client changes are live.
- Memento sweep, lessons from 29 Nov to 1 Dec: check a census red on the base before blaming your stack. A merged-tree check must include the conflict-marker census test. Before landing, run every unit file that imports a changed module.
- Files: history.md, TODO.md; the rest arrived by cherry-pick of reviewed crew commits.

## 2026.12.01 - Session c196b6ef (Mr. Radio 🦉, build manager; crew Rachel, Chloé, Arnold, Pocholo, all reaped with mementos) | Test VM promotion hardened: login check, VM changes overwritten, alerts closed

All on wip-v0.2.5, landed by fast-forward of reviewed commits; not pushed.
- Morning gcloud login check, and named failures for a lapsed login and a dirty VM (row 505b707a): 34b589c8b, 2a10d97b4, 182614735.
- Rick's ruling: the test VM is always overwritten from dev, and config reaches it by committing in dev. The promotion now discards VM changes and saves a patch first (row 4cb05d64, d32323faf; Chloé said Merge, every mutation caught). Rick switched the promotion off and on around the doc-viewer change (80930dcd0, bc948f1c1; row b8997859 a5a4ae679). It has had 7 clean runs since 16:30.
- After Rick approved them, I closed this morning's 8 promotion alert rows as superseded: one was a dirty-VM refusal, seven were the lapsed gcloud login.
- Answer sheet design (row cb2e0c52) carries Rick's 1 Dec rulings and is parked until Thu 3 Dec 10:30. It needs a kernel owner (row b2e35b29): `io/tmp/2026.12.01-kernel-needs-for-answer-sheet.md`. The urgent-speech floor is Cheech's row cca07fd3, in build.
- Files: history.md; the rest arrived by fast-forward of reviewed crew commits.
- Checkpoint 2026.12.01 20:20: promotion alerts closed; day documented.
- Rick, 20:25: drop the free-text grounding phase (row 5b08f0a4, already won't-fix). He also ruled that the trust removal does not wait for a PR.
- So I closed rows e78c8f7f and ceafaa66; all six removal steps had already landed. The removal guards pass at 4b2491895 (13 passed). Deleting the dumps on 13 Dec is held row f03859fe.
- Checkpoint 2026.12.01 20:45: trust retirement closed; board down to six rows.

## 2026.11.30 evening - Session 86eb81ab (Mr. Radio 🦉, build manager; crew Arnold, Clayton, Pocholo, Krishna, extra 1, Rachel, all reaped with mementos) | Info notification type P0, docker log rotation, four crew fixes landed; no v0.2.5 PR tonight

All on wip-v0.2.5, landed by fast-forward of reviewed commits re-applied onto the tip; not pushed.
- P0 ab036c1f (Rick, for the Lupin kernel): notification type `info` (0903c3a2e) plus a command-line test (080cd7229). Rick's check script, found on the test VM, prints "yes". Both servers restarted; María closed the row.
- Docker logs stream again (a220aeef6, row 4b99211e): 50m x 5 rotation; both containers recreated while idle.
- Landed: tiktoken-free disambiguator tests (c9f7db5ef), job cards naming the Lupin repo (ec98dff25) and the long-run test fix (9d154567f). Rick's vote-linking switch is on (ea455c9e0); measurement row dabd20f5 is held.
- Rick called off the v0.2.5 freeze and PR; rows e78c8f7f and ceafaa66 wait for his timing, re-ask 1 Dec 10:30. Gold-label row 38b66247 re-asks then too; phone-app `info` row 99550511 waits for approval.
- Files: history.md, src/conf/lupin-app.ini; the rest arrived by fast-forward of reviewed crew commits.

## 2026.11.29 evening - Session c4519c98 (Cheech 🌿, build manager; crew Tiberius, Maya, Rio, Tiffany, Clayton, Rachel, Pocholo; working through the night on Rick's broadcast 54e2011b) | Code health second repo: mobile scheduling, Dart duplicate check and mobile ledger landed

All on wip-v0.2.5, pushed at the 23:30 checkpoint.
- Batch 3 (4478375ef) held the mobile job rows, the mobile seat tools and the index coverage command. It also held three reuse fixes, the alert watcher fix (df7cfc99) and the full API docs (6eb177f2).
- Census caught three committed conflict markers in the plan file, removed in dd4b8a39c. Pocholo's wide run caught four switch tests missing the server wait, fixed in 4478375ef.
- Batches 4 (092cde730) and 5 (22d41303a): five duplicate-check reuse fixes and the podcast test that failed in parallel runs (e4d9adc3).
- Dart in the duplicate check landed at 567b1e56d. Its accuracy proof found 53 of 57, and census passed 2499. The mobile token ledger closed on one real 30,144-token lookup.
- Open: two vector refresh defects are fixed and in review. There is no live mobile refresh until they land. Six held rows wait for Rick's click.
- Files: history.md, TODO.md, the plan file (conflict markers); the rest arrived by fast-forward of reviewed crew commits.

## 2026.11.29 evening - Session 98363af1 (Mr. Radio 🦉, build manager; crew Sam, Arnold, Krishna; working through the night on Rick's broadcast 54e2011b) | Hands-off test VM promotion, doc viewer header buttons, trust retirement continues

All on wip-v0.2.5, not pushed (María and Cheech push at the 23:30 checkpoint).
- The test VM now promotes itself after each merge (row 459a500d done): c68b42991, f70a54a3a, f8532c1aa. A merge-started promotion of 1e73324a8 was clean at 22:17 with nobody pressing anything; later landings promoted the same way. Follow-ups are in held row 9163c10b.
- Doc viewer and file browser buttons moved into the fixed black header (row e6496dd8): 1e73324a8 plus a narrow-width test 2485a8a6e; :8000 browser tests 30 passed. Rick's approval of the look is still owed.
- Wiki librarian refuses a second run while one is going (67820ca0d, row fd87ba33 done). Flaky timing test 7594cd1f closed as a duplicate of fdf7bebfc.
- Trust retirement: the admin dashboard visual baseline was redone without the trust cards (e80fd9fcb). Arnold rebased the plan's table-removal steps (four and five) as c88fdb211, now in Krishna's review. Sam's docs cleanup (row 502381a7) is in Rachel's review.
- Answered Rick: each deploy also pushes the planning-is-prompting checkout and its global CLAUDE.md to the test VM.
- Files: history.md, TODO.md, the admin-dashboard baseline PNG; the rest arrived by cherry-pick.

## 2026.11.29 - Session 98363af1 (Mr. Radio 🦉, build manager; crew Maya, John, Rachel, all reaped with mementos) | Run now works, full 15-row pyramid green, v0.2.4 release notes, branch pushed for the PR

- Run now for the daily test promotion hands the job to a watcher on the host (07742be5c, 1c41407c4; row fd3f32ce, Rachel's verdict was merge). Rick pressed it at 15:36; it deploys 1c6221c88 to the test VM.
- Full pyramid (row 22d82a7f done). The :8000 rows passed at 98dfe3900: typescript 6,980, e2e_a 582, e2e_b 613, integration 496. The host rows passed at 1c41407c4 and 1c6221c88: unit 50,129, cosa 11,698, coverage 100%, bridge guard after Maya's fix (1c6221c88). Rick ruled that only the affected rows rerun.
- Trust data survey with a podcast (e3d18e2cc, row bee4f5db) and the trust retirement plan for v0.2.5 with Rick's five rulings (5145ab211, row e78c8f7f).
- Maya's five reviewed fixes (339fedb51, ad30a24b7, 6ce2fa7da, 604edefa2, 3cff28149) wait in seat-cc-author-mr-radio-1 for v0.2.5. John's answer-sheet design d0230def4 waits in seat-cc-author-mr-radio-2.
- Release notes for v0.2.4: README, WHATS-NEW.md, and VERSION-HISTORY.md, which now holds the v0.2.3 narrative. The branch is pushed on Rick's word and the PR opened (row 158ca5cc).
- Files: README.md, WHATS-NEW.md, VERSION-HISTORY.md, history.md.

## 2026.11.28 - Session b2013c72 (Cheech 🌿, build manager, 28 Nov) | Judge validated and missed, judge given the question

- Rick labelled 35 yes answers; the labelling page was rebuilt first (b90796f0f, row cb716f4f).
- Judge wording fixed and merged (a70261b5a), 24 of 24 sanity pairs.
- Validation missed on yes answers: every wrong forecast caught, 1 of 107 right ones passed (rows d05b85be, 5045ac94).
- Rick's blind answers matched the two AI readers 16 and 18 times of 28.
- Report and podcast: io/tmp/2026.11.28-judge-results-35-labels-status-cheech.md (job pg-2debf82d).
- Rick ruled the judge gets the question (row bcaf9569). Built at 86c827186, both sanity sets 24 of 24 after one reword.
- Reviewed and merged at 525a32f76. Trial on the seen sample: 65 of 107 right forecasts pass, 41 of 45 wrong caught.
- Next, 29 Nov: Rick and Cheech review the disagreements, then one reword. No new labelling before that.
- Bug filed: the validation report crashes on one reader's file shape (row 8a901fc7).

## 2026.11.28 - Session 494f6443 (Mr. Radio 🦉, build manager, 27 Nov evening to 28 Nov night) | Learner lanes, test safety guards, end-to-end plan, answer-sheet design, kernel settings on the test VM

All merged on the working branch, not pushed.
- Learner: multiple choice scored over scorable cards (f17e19caf). The write-in forecast was negative (1b3cd8da9). The new retrieval methods, exact and TF-IDF, gave no gain (row 59862dcb).
- Safety: database and live-server guards on unit tests. Four trust defects fixed; coverage floor 100 (e86af35c8); a failed promotion step keeps its output (006a5bd08 to 07a75d4ac). The promotion succeeded at 21:13 on 28 Nov.
- Plan for connecting learning, trust and principles end to end (a19017372, row 089c3bfd done), with a 19 minute explainer podcast.
- Answer sheet for unattended experiment runs: design and pause probe only, nothing built (3a7e0ec13, rows cb2e0c52 and 9f50a85d). A seat waited 2h18m with a named mechanism; overnight is untested. María's four questions are unanswered.
- Kernel settings from unified-headless-wrapper row 146 written in (cb561c9fa). Copied by hand to the test VM at 22:50. Its deploy stamp still reads 07a75d4ac.
- Next: full 15-row pyramid on 29 Nov morning (row 22d82a7f). Post-game owed: io/tmp/principle-learner-briefs/2026.11.28-post-game-receipts.md.

### Checkpoint | 2026.11.28 22:55 | Rick's 📷 (broadcast f50a0bca)

**Files**: history.md (the session's other files were already committed)
**Commit**: the commit carrying this entry

## 2026.11.27 - Session b2013c72 (Cheech 🌿, build manager, crew of 9, overnight) | Gold labels frozen, judge validation lanes 1 to 7 landed, truth labels on 355 pairs, batch amendment

All merged on the working branch and pushed at 23:00 on Rick's word.
- Gold page fix (9b1d76ac9). Gold labels frozen at projects-data/lupin/principle-learner/gold/2026-11-27/; the held-back slice is 257 items (row 05ea77a8 done).
- Judge validation crew, row d05b85be. Each landing had unit and census green and Chloé's approval.
  - Lanes 1, 2, 3 and 6 landed at f8b90a51d.
  - Lane 5, the principle store speed fix, landed at cd8b0a6e9 (row 83707ad2 done).
  - Lane 1's stance change, the doc-metrics page and the pair_page wiki section landed at 350e88469.
  - Lane 7, the re-score statistics, landed at 2f64395bf; Sam's 31 reuse lines at cbe24aa33, where the reuse gate passes.
- Draw pool pool-v4 (14,003 pairs, held-back cards removed). Reader truth labels are frozen on yes/no/neither 120 and multiple choice 80. Open-ended 80 and batch 75 are labelling now. No pair has been judged yet.
- Rick's rulings came before any open or batch label existed. He adopted his outside expert's plan, with batch as a 75-pair census. The 30 floor counts pairs, with card counts reported. Yes/no/neither results cover yes answers only. The expert's problem statement: io/tmp/2026.11.27-batch-judge-validation-problem-statement.md.
- Meaning labeller (Mr. Radio's row 457ade65) scored on the held-back slice: kappa 0.920 untuned, 0.937 tuned (second look).
- Files: history.md, .claude-session.md; code through the merges above.

## 2026.11.25 - Session 5078edf7 (Cheech 🌿, build manager, skeleton crew, no seats) | Principle learner status report, wiki rollups merged, duplicate check ruled, Rick's two rows chased

- Status report on the principle learner for Rick's broadcast 509a86e5, with a podcast: io/tmp/2026.11.25-principle-learner-status-cheech.md (not in git). Of 10 experiment phases, 3 are done, 1 is in progress and 6 wait, one behind the other, on Rick's gold-page export.
- Ten wiki-librarian rollups merged as 556f15118 (from ca00b157a, done by a subagent in a worktree and reviewed by Cheech). 39 stale pins re-pinned, 62 orphans and 3 orphan packages covered, 9 new pages. Symindex lint gives 0 findings in the ten packages and 34 elsewhere. Unit 770 passed, census guards 2383 passed.
- Duplicate check 82966288: both findings ruled distinct (`fail` has its own return contract; `final_records` already calls `split_by_time`).
- Row c3b4c8a4 closed: both prediction_engine `__pycache__` folders are owned by rruiz.
- Rick's two rows: the gold export (05ea77a8) and store bounding (83707ad2, where he asked for two hours at 10:59). The 13:02 card timed out, so both are chased at 10:30 Eastern on 26 Nov. At the end-of-shift orphan check, all eight of Cheech's blocked rows were given chase dates.
- Memento sweep (209 found, 8 kept for live seats, 201 trashed; 46 from 24 Nov digested). Lessons kept: the gold readers' rulings for yes/no/neither cards. No comment gives no_comment, and a comment that adds a condition gives support. Neither with a comment gives re_frame unless it clearly leans. rick_page reads its template from $LUPIN_ROOT, so pin LUPIN_ROOT to the tree under review. Sam's three non-blocking notes on the labelling CLI were not built, on Mr. Radio's word.
- Files: history.md, TODO.md, plus 41 wiki files under src/docs/wiki/ (in the merge).

## 2026.11.25 - Session 256a2409 (Mr. Radio 🦉, build manager, skeleton crew, no seats) | Post-games through doc-lint, three-way forecast shadow switch on, multiple-choice miss breakdown, Rick's blocker rulings

All merged on the working branch, not pushed.
- Post-games for 19 and 24 Nov rewritten so they pass doc-lint (3c9f4ff49, row 3c9c27de).
- Rick's skeleton-crew switch committed (660bc3097). The shadow-only three-way forecast switch is on, with tests pinned to it and a stale fake config fixed (ae7052030). Reviewer verdict: merge.
- Multiple-choice miss breakdown (row 7972fcaf, read-only, no model call): 372 of the 1,154 answered cards carry only typed write-ins and cannot be scored. On the 782 scorable cards Haiku is right on 655 (83.8%), against 81.2% for always picking the recommended option. The addendum is in the full-answer arm's results write-up under io/, which is not in git.
- Rick's rulings are in TODO.md under the 25 Nov decisions log. The two fix rows wait for his approval: the scoring report (3e733aa3) and the write-in outcome (9628b922).
- The daily test-promotion job failed because this host's gcloud login has expired. Row e0ba5f8b is blocked on Rick running `gcloud auth login`.
- Files: TODO.md, history.md, plus the session's earlier files (all committed): the two post-games, lupin-app.ini, and four test files.

## 2026.11.24 - Session d03f615f (Cheech 🌿, build manager; crew John, Maya, Clayton, Tiberius, Rio, Chloé, all released) | Gold labels: readers done, Rick's offline page with restore, agreement report; reuse-review pairs merged; a test-order leak fixed

- Gold labels (row 05ea77a8): both AI readers labelled all 856 items and agree on 829 (kappa 0.957). Rick's offline page (015f20beb) holds his 115-item blind share plus 21 disputes. Tonight's P0 (ab5e18c1f, row 585f62b8) adds restore from export, a card-type label and a compact layout, with the page id unchanged. The agreement report against the 0.7 bar is 7dee74059. The next step waits on Rick's export.
- Reuse review pairs (row c33f699e): all 27 findings ruled and merged, the JS lane in 3f3557466 and the Python lane in da56f7301. Four duplicate-check batches (73c44963, f0e2cc51, 6798e5da, 8682cacf) were ruled and closed.
- Fixes: the P3 unit-file helper (8bd275d58). A test-order leak of context_baseline's cached baseline is fixed with a guarded autouse reset; the culprit was test_online_prediction_engine_disabled. Also one `_fail`, and final_records calling split_by_time (15fcbf515).
- Rows: María owns her crew-rules patch, 62ad71be (Rick: "Maria handles Maria's patches"). Last Call is row 6d18054e.
- Files: src/cosa/repo/labelling/{rick_page.py, rick-page-template.html, rick_export.py, agreement_report.py}, src/scripts/build_item_card_types.py, src/conftest.py, src/tests/helpers/unit_files_reaching.py, the experiment plan's section 8.

## 2026.11.24 - Session 3169ca30 (Mr. Radio 🦉, build manager; crew Sam, Rachel, Krishna, Tiffany) | Full-answer arm, parser fix, Stop-hook cohort, v2 label freeze, model comparison, stranded mobile build deleted

All merged on the working branch, not pushed; each had a reviewer's pass plus unit and census green.
- Stop-hook yes/no cards: all 1,041 predate 40c5491f4. A cohort without them (3,519 cards) sits beside the old one, per Rick's "new cohort, keep old" (76b269815, row 244f6766).
- Full-answer arm, Haiku over the 1,926 cards of record: 1,211 right against 1,072 for the old baseline, and 1,248 after the parser fix. The parser now reads a field keyed by its question, and a list is a refusal, not a crash (2513249e9, ed489fd57, 0b388f68b; rows 1153d97b, 76e96ecd).
- Meaning schema v2 frozen, plus the 576-card sample builder (e5a56dd8e, row 9ee8a6c2).
- Model comparison on 500 cards drawn before any call (d510c2e11, 3a21a03cd): Haiku 65.6%, Sonnet 66.2%, Opus 66.6%. Undecided; Rick's choice is open (row 6f584f30, re-asked 25 Nov 10:30).
- Cheech's four duplicate fixes in the re-run script, with the old tests unchanged (9eff24e4b, row 43231429). The reuse gate passes on the branch.
- Evening P0 (row 7752958e): the stranded 24 MB src/lupin_app/static/lupin-mobile-test/ build was a copy of lupin-mobile's July 2025 build. It is deleted, and the mobile drift test now runs instead of skipping (8a0c1e487).
- Post-games for 19 and 24 Nov written but not committed: doc-lint refused 75 lines (row 3c9c27de).

## 2026.11.23 - Session 32f46545 (Mr. Radio 🦉, build manager; crew Rio, Sam, Pocholo, Tiberius, Tiffany, Krishna, John, Maya, Rachel, Chloé, Clayton) | Answer-signal pipeline built behind switches, end-to-end answer audit, audit fixes

**Resume here**: memento `.claude-memento-mr-radio-32f46545.md`. Every new switch is off.
1. **Rick's rulings**: the pipeline build may proceed. Job alert rows land queued (`f3111d4cd`), and alerts are live.
   - The 43 "organic" proxy rows from 5 Nov were test output. The neither switch stays off until 20 real answers per category.
   - Labeller row `7b86d55a`: all five questions are ruled. The pass is yes-only for now.
   - Gold labels row `0f5bbbb5`: two AI readers, plus a blind 20% sample that Rick labels.
   - The re-run of the later phases is approved but waits on the audit (row `1153d97b`).
2. **Pipeline merged** (row `5eca85f8`): `b4296b9c6`, `9a21ee5a4`, `a472c7bef`, `88ce93a7d`, `c1db41a84`, `0e39cbc02`, `30d43d020`, `9d09b0b97`, `1219cf4f1`, `57705a085`, `adfea7d44` and `d046c4a5d`.
3. **End-to-end answer audit** (row `c7b573e3`): 271 cells, of which 109 kept and 85 lost. The write-ups are in `io/write-ups/online-preference-learning/`. Audit fixes merged at `4456ac7b1`, `08fe45961` and `167cce452`.
4. **Login fix** (bug `807ffebc`): `caf7383aa` adds a read-only login tick. A failed login no longer reads as a plan limit.
5. **Also**: the bundle gate `1bd924b5e` (bug `416c967b`). Four endpoint tests went red at `08fe45961`; they are green again at `05e2accde`. An undeclared venv test is fixed at `587e92968`. Census guards are green at `05e2accde`. Sam's slice `d856c902c` is reviewed but unmerged, carried to 24 Nov.

## 2026.11.22 - Session dbff9ee1 (Mr. Radio 🦉, build manager; skeleton crew, subagents only) | Jev key on the VM, sessions folder cutover, Jev-down reuse re-check

**Resume here**: memento `.claude-memento-mr-radio-dbff9ee1.md`. No live seats.
1. **Closed**: `a65a6de3` Jev key on the VM (`9487d571c`), `138c1c8f` VM promotion, `7916fc6f` Jev 402 handling (`417812134`), gate `e38a504a` TypeSafe top-up.
2. **Sessions folder cutover** (row `f40c5b75`, done): Lupin's session bridges moved from `~/.claude/sessions` to `~/.claude/lupin-sessions` (`f30216677`, `e8f253162`); dev, test, arbiter and the VM verified.
3. **Skeleton crew test** rewritten to pin where the settings are read, not their values (`88b5ee060`, Rick's ruling).
4. **Reuse re-check** (row `5f177709`, queued): all 260 rulings made while Jev was down were looked up again. 86 now match older code and still need their source read. Files: `io/tmp/mr-radio-jev-down-recheck-*`.
5. **Last Call** `edb017dc`: closed with session end, push and backup.

## 2026.11.21 - Session 189a73eb (Mr. Radio 🦉, build manager; crew John, Rio, Sam, Krishna, Maya, Clayton, Chloé) | Preference learning: phases six and seven on live, reuse gate green, test VM promotion fixed

**Resume here**: memento `.claude-memento-mr-radio-189a73eb.md`. No live seats; every crew memento is in `io/mementos/`. Row `138c1c8f` waits on Rick's word for one hand deploy to the test VM (chase 22 Nov 10:30).
1. **Switched on**: phases six and seven, for live measurement (`b88aa15b7`). **Merged**: eight wiki rollups, the shared proxy writer (`d5bf23f2f`) and the shared switch reader (`01ebc9005`).
2. **Reuse gate** (row `6bae9162`, done): 404 refusals down to 0 across all lanes; Maya's lane merged at `950440ee9`.
3. **Test VM promotion** (row `138c1c8f`): four faults are fixed in `372ab5b92`, `c1bb54335` and `a9400d928`. They are the sha misread, the refused alert rows, the INI overwrite with a VM block, and the CLAUDE.md and planning-is-prompting sync. The VM itself is untouched.
4. **Filed, held for Rick**: `831b5c3d` (spawn-session tests fail when the config block variable is set) and `7916fc6f` (`fetch_similar` returned CALL_FAILED for two seats).
5. **Rick's rulings** are in the TODO.md 21 Nov decisions log.

### Checkpoint | 2026.11.21 21:53 | Decisions log and history entry

**Files**: history.md, TODO.md
**Commit**: 6007f5af7

## 2026.11.21 - Session 756b6129 (Cheech 🌿, build manager; crew Pocholo, Tiffany, Tiberius, Rachel, all reaped) | Principle learner: run 2 finished, the paper, Rick's stop ruling, the post-game, and a yes, no and neither review

**Resume here**: memento `.claude-memento-cheech-756b6129.md`. No live seats.
1. **Run 2 and the paper**: the limit fixes merged (`fe3f226c0`, `59dcaec06`). The paper merged at `e3f3cd809`. Rick ruled to stop before layer 2 (decision c0ea73ef).
2. **Post-game** committed at `cf8c3f9de`. Rulings are in the TODO.md 21 Nov decisions log. Two open threads are filed as held rows (b690a3a9, 7588ecc2).
3. **Evening review, preview only, the paper unchanged**: every forecaster could answer only yes or no. So the 108 neither cards (14% of yes/no) were misses for all of them, and comments were stripped.
   The stop count (67 against 115) holds for the question as frozen, but that question left out neither, qualified answers and re-frames.
   The yes/no default is usually "no" while the written advice is usually "yes".
   Previews are in `io/tmp/principle-learner-briefs/` (the two addendum reviews and the explainer); explainer podcast pg-10d3e247. Rick's decisions on reopening and on an addendum are not yet asked (row bc6d0f28).

**Files**: history.md, TODO.md, src/docs/post-games/README.md, src/docs/post-games/v0.2.4/2026.11.21-principle-learner-phase-4-post-game.md

## 2026.11.20 - Session 77f78b28 (Cheech 🌿, build manager; crew Pocholo, Tiffany, Rachel, John, Tiberius) | Principle learner: phases one, three and four freeze closed; archive replay restarts as run 3

**Resume here**: memento `.claude-memento-cheech-77f78b28.md`. Respawn Pocholo from `io/mementos/pocholo-3435e1dc.md` for run 3 (row f76b6d96).
1. **Closed**: the phase one gate and phase one, the phase three gate and phase three, and the phase four freeze (lag 0). Also closed: the Opus proof (bar met), draft at reveal, the principles forecast and Opus twins (switches off), and John's wiki and duplicate-check rows.
2. **Archive replay**: Rick ruled the window starts on 10 Sep. Run 2 stopped at ask 1,000 of 1,926, because principles passed the 500 limit near ask 850. Rick ruled (ec0f8813) that the limit moves into `lupin-app.ini` at 5,000 for run 3. Follow-up decision 341e6e3f: how to keep the principle store bounded.
3. **Duplicate checks** a72cf7dd and b836481a: 16 verdicts, one duplicate (`archive_replay.read_jsonl`), which goes into the run 3 change.

**Files**: history.md

## 2026.11.20 - Session b53537e4 (Mr. Radio 🦉, build manager; crew Rio, Clayton, Sam, Chloé, Krishna) | Preference learning: phases six, seven, eight and twelve merged; shadow recorders on

**Resume here**: memento `.claude-memento-mr-radio-b53537e4.md`. No live seats; every crew memento is in `io/mementos/`. The recall half of phase eleven (`59862dcb`) waits on live measurement of phases six and seven.
1. **Merged and reviewed, census green**: phases six, seven, eight (shadow) and twelve, and the judge switch. The retro is `src/docs/post-games/v0.2.4/2026.11.20-mr-radio-opl-remediation-crew-post-game.md`.
2. **Evening**: phase eight wired into live asks in shadow (`1f95f6732`). Trust success counts an approval (`04f2c093b`). Shadow rows store the forecast (`57ae9c765`, `1a5726c39`). `:7999` was bounced after each merge.
3. **Rick's rulings** are in the TODO.md 20 Nov decisions log.
4. **P0 bug `663f08d4`**: proxy_decisions rows now carry the id of the notification that asked (`4baf79787`, Sam; reviewed by Chloé). Before it, 0 of 70,583 rows joined.

### Checkpoint | 2026.11.20 23:00 | Tonight's rulings into the decisions log; history entry

**Files**: history.md, TODO.md
**Commit**: f348adf3e

### Checkpoint | 2026.11.20 23:30 | Closing time: the P0 merge recorded

**Files**: history.md

## 2026.11.19 - Session ec5dd3e7 (Cheech 🌿, build manager; crew Tiberius, Rachel, Chloé, Pocholo, John, Tiffany, Clayton) | Principle learner: migrations applied, extractor tested live, headings approved

**Resume here**: memento `.claude-memento-cheech-ec5dd3e7.md`; crew mementos in `io/mementos/`. Open: row 2c1a8dbf, wiring the extractor to Rick's 14 headings (held for approval). Also open: the fixture-replay closing gate c1e30b89. The principles forecast and Opus twins wait on Mr. Radio's re-plan (chase 20 Nov 11:00).
1. **Merged and reviewed, census green**: the capped review card (dbac381f3) and the per-arm report command (1936d1d3f). Tiberius's tool chain moved every SQLite hook to scratch_db (2d734a09c, 343507a4d). Also merged: two duplicate-check fixes (671cf19af) and the done-queue fix (308a214e1). The extractor enqueue after each answer is off until live shadow (3519c98ab).
2. **Migrations**: on Rick's approval, Cheech applied d3a6c1e8b5f2, e5b7d9a2c418 and f8c2d6a14e37 to lupin_db_dev and lupin_db_test at about 21:34 (gate 14036043); the no-restart warning was withdrawn.
3. **Extractor probe** on :8000: one Sonnet call in 3.67 s (row 8be193e8 closed). It found GET /api/get-queue/done returning 500 with an extractor job listed, fixed by John (16cf3384).
4. **Rick's rulings**: extractor jobs show in his queue (e3f3401d). He found the principles list broadly plausible. The crew merged 60 dimensions into 14 headings, which he approved (a8035781).
5. **For Rick**: a status report and an explainer on how principles are used, both with podcasts, in `io/tmp/2026.11.19-principle-learner-*-cheech.md`.

**Files**: history.md

## 2026.11.19 - Session 67865d63 (Mr. Radio 🦉, build manager; crew Rio, Tiffany, Sam, Clayton, Maya, Chloé, Krishna) | Preference learning: missing question vectors done, report read by Rick, 3,608 vectors in the database, no added context helps

**Resume here**: memento `.claude-memento-mr-radio-67865d63.md` (self re-spin at 17:45; the evening is the last numbered line below). Every crew seat is reaped with a memento in `io/mementos/`, Krishna last at 18:57. Working-branch head is 343507a4d or later.
1. **Four-column report** merged at 84d30f247 and read by Rick (P0 row baf87206 closed). Before and the same asks on new vectors both give 177 of 391, because the vectors are unchanged. All 3,608 asks give 392 of 1,083. Always-yes beats the predictor on yes/no in every column.
2. **Database**: on Rick's typed go, Clayton wrote 2,306 cases and stamped all 3,608 asks with one encoder version (log 910a68efc; row 52f3baee).
3. **Context comparison** merged at c617d07bc, 971715807 and 1a46bb748 (row 06ba9708). Of 1,083 asks: Q 392, Q+A 384, Q+O 392, Q+P 358 (worse), Q+H 389. Report: `src/conf/prediction-context-arms-report.md`.
4. **Cross-track with the Principle learner** (Maria, Cheech): the agreements are recorded on re-plan row 47865511. Krishna reviewed four of Cheech's changes for the remediation side.
5. **Migrations**: Rick applied Cheech's three migrations at about 21:34. Both databases are at f8c2d6a14e37, and Cheech posted that the servers may be restarted.
6. **Held for a lupin-mobile session**: Tiffany's 74 uncommitted wiki edits (rows 8ffe2165 and 1b39821a; the file list is on 8ffe2165).
7. **Evening**: the eight blocked phase rows now point at the re-plan gate, not the closed checkpoint row. Each is chased at 10:30 on 20 Nov. Krishna was reaped once Cheech confirmed that no review needed him. For Rick's broadcast I wrote a status report, `io/tmp/2026.11.19-preference-learning-remediation-status-mr-radio.md`, and started its podcast (job pg-d837d3eb). Rick set the re-plan (row 47865511) for 10:30 tomorrow morning.

**Files**: history.md, TODO.md, the remediation plan (3031c865a)

## 2026.11.18 - Session d6956394 (Mr. Radio 🦉, build manager; crew Sam, Rio, Tiffany, Chloé, Clayton, Maya) | Preference learning: plan cascade closed, six of twelve phases done, the replay baseline at 14 of 17 steps, database restored

**Resume here**: memento `.claude-memento-mr-radio-d6956394.md` (final line 23:30). Crew reaped with mementos in `io/mementos/`; respawn each with `seed_memento`. Working-branch head is 8e925c4dd.
1. **Plan**: cascade `cascade-opl-remediation` closed (María) and merged as 29e9b0ec2; 64 board rows approved by Rick. The task list is `io/write-ups/2026.11.18-online-preference-learning-task-list.md`.
2. **Built and merged, each reviewed with census green**: six whole phases and 14 of the 17 replay baseline steps. Half B e2e ts-6221cc6c passed 604 of 604 on d17a269e1.
3. **Database**: `prediction_decisions` lost 1,559 rows to an unnamed DELETE between 18:20 and 19:05 UTC. Clayton restored 1,531 from the backup and re-ran the backfill on Rick's typed go; `log_statement=mod` is now on (row 69cc0bb6).
4. **Measured** (retune report at a89351f83): only 1,302 of 3,608 asks are replayable, because 2,306 have no question vector. Rick made the plan to build them P0 (row baf87206); Rio's draft is ce101d191 on `refs/rio/missing-vectors-plan`.
5. **Open for the morning**: Rick answers the five vector questions. Tiffany's checkpoint report 8d748e033 on `refs/tiffany/step9-checkpoint` goes to census and Chloé. Then come Maya's coverage close and Rick's re-plan of the later phases (row 47865511).
6. **Memento sweep**: 7 trashed, 29 kept for live and respawning seats. The digest held no new lessons; the spawn-index lesson is already in the 17 Nov entry.

**Files**: history.md, TODO.md

## 2026.11.18 - Session 4def4e05 (Cheech 🌿, manager; crew John, Pocholo, Tiberius) | Reuse remediation: spend-run leak, audit cap, tie fix and probe retry merged; Opus proof at 0.7995 waits on 15 labels; :7999 unblocked

**Resume here**: memento `.claude-memento-cheech-4def4e05.md` (amended 18 Nov evening). No live workers.
1. **Merged**: John's f24ef13dc closes the spend run of a failed lookup and caps the audit queue at what the ledger can pay for. Pocholo's a41c2515e stops the gate-runner test from setting `core.bare` on the shared repo. John's 9375dbb3a adds 17 reuse outcome lines. Pocholo's 10902745e and 12fe78901 tie a baseline finding by a ruling line only. John's 18af7bce2 and 7f757798c retry a probe stream that ends with no result, then count it as PROBE_FAILED beside the miss rate.
2. **Measured**: the Opus proof pools to 351/439 = 0.7995 against the 0.80 bar (Fable scored 127/157 = .809). The yield-trace re-measure found 66 of 70, a miss rate of 0.057 (it was 0.171).
3. **Rick's rulings**: label the 15 flags, with Jason as the second labeller. Delete the 580 mis-tied audits (done). Keep the set at 400 until the experts answer, and close the 60M run. Delete both conflicting `prediction_log` duplicates so migration `b4d8f2a61c07` could run (done, `:7999` healthy at 18:37). Full entries are in TODO.md's Decisions Log.
4. **Open**: 2315c65c waits on labels (chase 19 Nov 10:30), and 80bd7ed3 and 40e46c73 wait on the experts. 0bcecc27 is held: show the rules on the pair-labelling page. 8 code-health rows chase on 20 Nov.

## 2026.11.17 - Session 9da01ad8 (Cheech 🌿, manager; crew Tiberius, Rio, Krishna, Sam, Maria, Rachel; peer Mr. Radio) | Duplicate-check remediation merged, 70 new findings ruled and their 7 fixes merged, TypeScript tier green at 100%

**Resume here**: memento `.claude-memento-cheech-9da01ad8.md` (amended 22:20). Working-branch head is c4072524c, pushed at session end.
1. **Merged, each reviewed**: rows 557ef00a, b9cf6490, 9cc37a94 and 44efa636, the 33 fixes from 16 Nov. Also 25f4905e (`WorktreeContext._locked` default, f59a186ff) and 9fe7d0b0 (secret-scan fixture, 7c319e9ff). Also b34a67fa and 106899b9 (79 wiki re-pins, b36bbacd3) and Mr. Radio's explainer a59f1ac3 (1ba29045b).
2. **Duplicate check 17 Nov**: Sam and Maria ruled 70 findings on 828aaa20, 63 distinct and 7 extend. The 7 fixes merged as fc2cc64eb (Python) and c4072524c (TypeScript).
3. **Gates at c4072524c**: census 2,237 passed; reuse gate 95 passed, 0 failed. Sam added the `SEARCHED` line missing since cf9d61c55. TypeScript tier ts-fe559c31: 6,844 passed, c8 100/100/100/100.
4. **Held for 18 Nov**: Mr. Radio's remediation plan 4df74e3d2 (row 94a8f561, unapproved); Rick said no work on it tonight. The last two code-health phases wait on Tiffany's lupin-mobile row e1778814; Rick declined a cross-project spawn.
5. **Lessons**: a seat's spawn index follows its session name, so slice work by persona after the spawn. Seats are denied `duplicate_check_verdicts`, so they write lines to a file and the manager runs the writer.
6. **Memento sweep**: 302 trashed, 7 kept for Cheech and Mr. Radio. From the last two days: the guards refuse a `git restore` of the app INI, so only the jobs accordion clears a cron switch line.

**Files**: src/rnd/README.md (merge resolutions); history.md
