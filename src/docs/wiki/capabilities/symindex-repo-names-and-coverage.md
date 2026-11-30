---
capability: symindex-repo-names-and-coverage
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.repo.symindex.__main__.coverage_gap@ba603d47cd
  - cosa.repo.symindex.paths.wiki_root@fdfe34dfe0
  - cosa.repo.symindex.spec.repo_keys@dfd2a47922
---
# Symbol index: repo name, wiki folder and coverage
Three helpers around the [[symbol-index]].

## What they do
- `repo_keys( root )` returns `( config, name )` for a checkout, the pair `spec_for` and `tests_spec` take. A worktree reads its main repo's keys.
- With no manager to build it raises `DEPENDENCY_MISSING`, so a repo with keys is never silently detected.
- `wiki_root( root )` returns the checkout's wiki folder: the key `external repo <name> wiki dir`, else `src/docs/wiki`. It creates nothing.
- An absolute path or one with `..` in that key is refused.
- `coverage_gap( spec, dirs, suffixes )` compares the files the index selects with the files git tracks under those folders.
- It returns both counts and the paths found on only one side. It says nothing about whether a file parsed.
- The command is `python -m cosa.repo.symindex coverage`. It exits 1 on a difference or an empty index.
