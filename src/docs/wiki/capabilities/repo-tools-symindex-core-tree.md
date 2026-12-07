---
capability: repo-tools-symindex-core-tree
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.symindex.spec.IndexSpec@4c5716a55d
  - cosa.repo.symindex.spec.NotARepo@51835f1312
  - cosa.repo.symindex.spec.all_files@9b1b676e82
  - cosa.repo.symindex.spec.git_toplevel@2b61563bc7
  - cosa.repo.symindex.spec.is_lupin_tree@2e91e30932
  - cosa.repo.symindex.spec.iter_files@59eb28bc46
  - cosa.repo.symindex.spec.manifest@f74658b557
  - cosa.repo.symindex.spec.skipped@322fae842b
  - cosa.repo.symindex.spec.is_test_path@d43ece9f59
  - cosa.repo.symindex.paths.data_dir@c20448be9c
  - cosa.repo.symindex.paths.index_readable@7cb2af5d9a
  - cosa.repo.symindex.paths.registered_repo_names@9ff11b29de
  - cosa.repo.symindex.errors.DependencyMissing@0301641e93
  - cosa.repo.symindex.errors.StaleExtractorLogic@966c06e0ce
  - cosa.repo.symindex.build.logic_on_disk@3c33268bad
---
# Symbol index: which files, where output goes

`spec_for` and `default_out_dir` are on [[symbol-index]]. This page holds the pieces they are built from.

## Choosing the tree
- `git_toplevel( start=None )` returns the git working-tree root holding `start` (default: the current directory). It raises `NotARepo` outside a work tree.
- `is_lupin_tree( root )` is true when `src/cosa` and `src/lupin_mcp` both exist under `root`.
- `IndexSpec` holds one answer: `root`, `name`, the Python, JavaScript and Dart roots, and the `module_base` for module names. It holds the skipped directory names, and `skip_globs` for file patterns. It may also hold `scopes`, the record scopes it publishes as searchable. Its constructor checks no directory.

## Which files count
- `skipped( rel_path, skip_parts, skip_globs=() )` is true when a directory part is in `skip_parts`. So is a path that matches a `skip_globs` pattern whole. It is also true when the name ends in `.d.ts`, `.min.js`, `.g.dart` or `.freezed.dart`. The file's own name is never matched against the directory names.
- `skip_rule` takes the same arguments and names the rule behind a skip. That is the first directory part in `skip_parts`, else the first matching pattern. Failing both it is the matching suffix, else `None`. `skipped` is true when it names one.
- `iter_files( spec, roots, suffixes, skipped_into=None )` returns the sorted, de-duplicated absolute paths under `roots` with one of the suffixes, leaving out skipped ones. A dict passed as `skipped_into` receives each dropped path and its rule.
- `all_files( spec )` is the union of the Python, script (`.js`, `.mjs`, `.cjs`, `.ts`, `.tsx`) and Dart lists. `manifest` reads it. The build makes its own three `iter_files` calls, so the two populations are not tied by one shared function.
- `manifest( spec )` is a sha1 over each indexed file's relative path, mtime in nanoseconds and size. An added, deleted, resized or touched file changes it.

## Output and failures
- `data_dir( index_root )` returns the reuse-review data folder of the repository: the fleet data root of that repo plus the `reuse review data subdir` setting. A worktree resolves to its parent checkout. The folder is not created. It raises `CandidateError` `STORAGE_KEY_MISSING` when neither the INI key nor its override is set.
- `DependencyMissing( what, detail="" )` is raised for an absent node, typescript, dart or analyzer. Its `what` attribute names the tool, and the build records it in `missing_dependencies`. `build` raises `StaleExtractorLogic` and writes nothing when the extractor logic the process loaded differs from `logic_on_disk()`. A tool server started before an extractor fix so cannot point `current` back at an old index; restart it.
- `index_readable( root )` is the test every `NOT_LUPIN_TREE` site shares. It is true for a lupin tree, or a registered repo with a built, published index. `registered_repo_names` reads the `external repos` list. `is_test_path` is true for a path with a `tests` folder.
