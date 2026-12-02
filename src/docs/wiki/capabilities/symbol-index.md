---
capability: symbol-index
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.symindex.__main__.main@051e679c18
  - cosa.repo.symindex.build.build@a41852833c
  - cosa.repo.symindex.build.is_fresh@000012c2c9
  - cosa.repo.symindex.build.ensure@62fa11833c
  - cosa.repo.symindex.build.environment@a85e449992
  - cosa.repo.symindex.py_index.pin@c0bd7387a7
  - cosa.repo.symindex.spec.spec_for@05ddb40de5
  - cosa.repo.symindex.paths.default_out_dir@f298ce42ab
  - cosa.repo.symindex.wiki_lint.queue@89c508ab1c
  - lupin_mcp.reuse_tools.prepare@a37b6ec21c
---
# Symbol index

`cosa.repo.symindex` lists every Python, JavaScript, TypeScript and Dart definition in a tree with a content pin. Wiki pages quote those pins, and the reuse tools search the list. See [[reuse-search-tools]].

## Building it
- `python -m cosa.repo.symindex` has the subcommands `build`, `fresh`, `dups`, `diff`, `lint` and `coverage`. `build` writes a `gen-<hash>` folder holding `symbols.jsonl` (public symbols), `symbols-all.jsonl`, `symbols.md`, `routes.md` and `header.json`.
- A `current` link names the live folder, and an exclusive lock serializes builds. Only the newest three folders are kept. A process whose loaded extractor code differs from the code on disk cannot build (see [[repo-tools-symindex-core-tree]]).
- Every build re-reads every file. There is no per-file cache. `is_fresh` compares a hash of each file's path, mtime and size, so a bare `touch` makes the index stale. `build`, `ensure` and the CLI read the repo's own `index *` keys through `spec_for( root, config, name, missing_ok=False )`. `missing_ok` is True only for a tree read at an older commit, where a configured source dir may not exist yet. `lint` takes its wiki folder from the repo (`paths.wiki_root`, the repo's `wiki dir` key, else `src/docs/wiki`) unless `--wiki` names one.
- In the Lupin tree the output goes to `src/docs/index`. Any other repo writes under the fleet data root. `coverage --dirs D... --suffixes S... [--root R] [--exclude-dirs N...] [--exclude-suffixes S...]` compares two file sets. One is the files the index selects; the other is the files git tracks under those dirs and suffixes. It prints `indexed`, `tracked`, `only_in_index` and `only_in_git`. It exits 1 on any difference or when the index selects no file; the index settings play no part in what counts as tracked.
- Lupin's Python roots are `cosa`, `lupin_cli`, `lupin_mcp`, `lupin_app`, `lupin_arbiter_app`, `lupin_model_server` and `scripts`. Its script roots are `lupin_app/static/js`, `scripts`, `cosa/repo/symindex` and `conf`, and hold both JavaScript and TypeScript. Tests, migrations and `rnd` are skipped.
- A Flutter tree (`pubspec.yaml` plus `lib/`, such as `lupin-mobile`) is indexed as Dart. Any other tree gets every `.py`, `.js`, `.mjs`, `.cjs`, `.ts` and `.tsx` file, minus the same skipped folders and `.d.ts` and `.min.js` files.

## Symbols and pins
- A symbol is a class, function or method. Python names starting with `_` and nested helpers are not public, but `__init__` is. `__all__` is ignored.
- TypeScript symbols are top-level functions and classes, their public methods, constructors, getters and setters. A top-level `const`, `let` or `var` set to an arrow or function expression is also listed. Interfaces and types are not listed.
- A Python pin is the first 10 hex of a hash of the syntax tree with docstrings removed. Comments and whitespace do not change it, and an edit that changes the tree does.
- The `pin_algorithm` string joins the Python version and a hash of the extractor code. It adds the TypeScript version for a tree with JavaScript or TypeScript, and the Dart parser's for Dart.
- `lint` has seven kinds: `stale`, `dangling`, `unindexed`, `orphan`, `orphan_package`, `pin_algorithm_changed` and `pin_algorithm_missing`. An `orphan` is a public symbol in a documented package that no page pins. An `__init__`, a `quick_smoke_test`, a method of a pinned class and a Dart constructor of one are not orphans.
- `orphan_package` is one finding with a count for a package that has no page. A changed or missing `pin_algorithm` switches `stale` off for every page.

## Failures and callers
- `build` exits 3 when any tool is missing, such as node, TypeScript or the Dart analyzer, and the index is built without it. A Python or Dart file that will not parse is listed in `unparsed` and skipped.
- If node itself fails, `build` crashes with a traceback. `fresh` exits 1 when stale. `lint` exits 1 on a finding. `dups` reads Python and script files, private and nested ones included (`--public-only` drops them), and leaves out bodies under 25 nodes. `dups` exits 1 on a finding. With node or the compiler missing it reports Python only, names the tool in `provenance.missing_dependencies` and exits 3.
- `reuse_tools.prepare` is the one runtime reader, through the MCP tools. It reads the searchable listing, the public and private definitions, with any stored purpose line attached. It calls `ensure` and answers `INDEX_STALE` if that raises. With `include_tests` it also ensures a tests index in its own folder. `build` and `ensure` take an optional spec for that. Where the index reads Dart it refuses `include_tests` with `TESTS_NOT_OFFERED` before building.
- No INI key and no hook uses the index. The environment variables `LUPIN_REUSE_DATA_DIR` and `LUPIN_REUSE_OUT_DIR` move its folders for the reuse tools only. The CLI uses `--out`.
