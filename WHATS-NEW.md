# What's New

The full narrative for the current release. The README carries a short summary and links here.

The narratives for earlier releases are archived at the end of [VERSION-HISTORY.md](VERSION-HISTORY.md), under "Full release narratives". For the older per-feature changelog, see [CHANGELOG.md](CHANGELOG.md).

---

## What's New in v0.2.5 — code health in a second repo, code health as a package, and a map of the fleet

v0.2.5 ran from 29 November to 6 December 2026: 825 commits (790 without merges) across 1,924 files. It took Lupin's code-health tools out of Lupin. They now run on the lupin-mobile app and on the kernel repos, and any registered repo can install them with one command. Alongside that it added a fleet map, retired the trust system, and replaced the podcast-for-Rick doors with one approved-job door.

- **The code-health tools run on a second repo.** They run on lupin-mobile as well as Lupin, with Dart support. They are the duplicate check, reuse review, wiki librarian, search vectors, shadow audit and doc lint. Every job card names the repo it serves.
- **Code health is an installable package.** One command, `python -m lupin_mcp.code_health_onboard`, registers a repo and sets up its hooks and scheduled jobs. The steps are in [code-health-onboarding.md](src/docs/code-health-onboarding.md). A per-repo merge gate runs doc lint and the reuse gate on the `:8000` test server.
- **Kernel onboarding.** The unified-headless-wrapper kernel and its builder come under the code-health tools. A pre-deploy check blocks a test-VM deploy whose settings lack one the kernel requires.
- **Fleet map.** Each seat publishes a short report of what it is doing. An overlay in both web clients matches those reports against fleet state and the task store, and a "blocked on me" pop-up messages the manager.
- **Trust system retired.** Its code, pages, settings, tests, docs and two database tables are gone ([decision record](src/docs/decisions/2026.11.29-trust-system-removed.md)).
- **One approved-job door.** It replaces `podcast_for_rick` and its three old doors: a yes on a card starts that card's job.
- **Action-required cards sit above the open pane** in horizontal layout, instead of replacing the abstract or document, in both clients.
- **Tests and gates.** Flaky and order-dependent tests were fixed. The PR gate runs 15 steps, and its coverage now includes the test server's own start-up code.

**The full pyramid**

All 15 rows of the merge pyramid passed on 6 December. Unit gave 52,022 passed, cosa 10,969, TypeScript 7,187, e2e half A 617, half B 607 and integration 494. Coverage was 100% of 124,863 Python statements and 36,506 branches, including the test server's start-up code.
