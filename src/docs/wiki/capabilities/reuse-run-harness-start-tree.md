---
capability: reuse-run-harness-start-tree
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  lupin_mcp.reuse_harness.start_tree.matches@e805e12d79, lupin_mcp.reuse_harness.start_tree.removed_paths@ed4e5b625c, lupin_mcp.reuse_harness.start_tree.scrub@949dcab5ef,
  lupin_mcp.reuse_harness.start_tree.blocks@4f9e1478ea, lupin_mcp.reuse_harness.start_tree.names_any@22ae920831, lupin_mcp.reuse_harness.start_tree.link_words@e1b7460dee,
  lupin_mcp.reuse_harness.start_tree.leaks@cdd2d819f8, lupin_mcp.reuse_harness.clean_plan.main@5baf61ef39, lupin_mcp.reuse_harness.clean_plan.clean@a7f633dff5,
  lupin_mcp.reuse_harness.clean_plan.sections@8a9ef62808, lupin_mcp.reuse_harness.clean_plan.keep_sections@5ab6c207e6, lupin_mcp.reuse_harness.clean_plan.drop_blocks@c738e52edc,
  lupin_mcp.reuse_harness.clean_plan.replace_all@2367714ea4, lupin_mcp.reuse_harness.clean_plan.refuse@7e3c695203, lupin_mcp.reuse_harness.start_tree.about_client@e2ea6b89cd,
  lupin_mcp.reuse_harness.start_tree.client_names@87ea8e05a7, lupin_mcp.reuse_harness.start_tree.client_pins@d9a670664a, lupin_mcp.reuse_harness.start_tree.is_server_test@8880ee9f80,
  lupin_mcp.reuse_harness.start_tree.media_files@79d11373a4, lupin_mcp.reuse_harness.start_tree.name_pattern@cf7aa20754, lupin_mcp.reuse_harness.start_tree.strip_blocks@56c4795c3f
]
---
# Reuse run harness: the starting tree

What a run's tree leaves out, and the clean copy of the build plan it carries. The worktree port applies both ([[reuse-run-harness-worktree]]).

## Rules (`start_tree`)
- A remove or keep entry is a path, a folder or an fnmatch pattern. `matches` answers it, and `removed_paths` expands entries over the tracked paths, minus the spared ones.
- Every arm loses the study's records, the harness, its tests and its wiki pages. `commands.py` and the package file stay, because other modules import the command runner.
- `CLIENT_PATHS` removes the client's tests and test pages from every arm. `about_client` also removes, by content, a test or capability page about a client module.
- `media_files` names every picture, video, PDF and archive. Each leaves every arm, and one that stays is `START_LEAKS`.
- `client_names` lists what can point at a non-host client module, and `name_pattern` searches for those as whole words. `client_pins` spots a capability page that pins one.
- `is_server_test` spots a test that imports server code, which every arm keeps.
- `strip_blocks` drops the markdown blocks that name a client module, so server documents stay without them.
- `scrub` drops each markdown block that names a word, case ignored; `blocks` splits the text and `names_any` tests one. `link_words` adds the file names of removed wiki pages, so links to them go too.
- `leaks` returns the files a search found that no keep entry covers.

## The clean plan (`clean_plan`)
- `python -m lupin_mcp.reuse_harness.clean_plan [--source PATH] [--out PATH]` prints or writes it; `main` returns 1 on a refusal. In a run's tree it sits at `src/docs/notifications-client-build-plan.md`.
- `clean` keeps four sections (`keep_sections`, over `sections`), drops listed blocks (`drop_blocks`) and applies exact replacements (`replace_all`).
- Each rule's anchor must be found exactly once. A missing feature or build step, or a forbidden word left in the copy, is also refused. `refuse` raises `PLAN_NOT_CLEAN`.
