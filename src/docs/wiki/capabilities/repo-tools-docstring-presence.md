---
capability: repo-tools-docstring-presence
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.docstring_presence.missing_docstrings@86492a770d
  - cosa.repo.docstring_presence.definitions@946c91ad50
  - cosa.repo.docstring_presence.is_test_path@41316b81ee
---
# New definitions without a docstring

`cosa.repo.docstring_presence` finds the functions and classes a change adds with no docstring. Two callers ask it: [[test-suite-per-repo-merge-gates]] and [[code-health-commit-gate]].

## What it does
- `missing_docstrings( root, base, source_dirs, test_dirs, skip_parts, skip_globs )` returns `( checked, problems )`. With a `base` commit it compares that commit with `HEAD`. With `base` None it compares the staged bytes with `HEAD`.
- A definition is new when its qualified name is absent from the earlier copy of the file. A renamed file is read at its old path.
- `definitions( source )` lists module-level functions and classes, and those nested in classes. It returns None when the source does not parse.
- `is_test_path( path, test_dirs )` is True under a test folder, or for `test_*.py`, `*_test.py` and `conftest.py`.

## Invariants
- A file that does not parse counts as one check and one failure.
- A function or class nested inside a function is not checked.
- The module uses only the standard library and this package, so a commit hook can load it without the server's packages.
- A git failure raises `RuntimeError`.
