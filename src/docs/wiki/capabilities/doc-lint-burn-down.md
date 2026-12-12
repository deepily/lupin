---
capability: doc-lint-burn-down
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.doc_lint.burn_down.main@12d96fb16b
  - cosa.repo.doc_lint.burn_down.lint_check@74f9678cda
  - cosa.repo.doc_lint.burn_down.docs_only_check@f9cbab747d
  - cosa.repo.doc_lint.burn_down.missing_check@76d7aadbf9
  - cosa.repo.doc_lint.burn_down.pairs_check@e5dc07e03b
  - cosa.repo.doc_lint.burn_down.verdict_check@2b93044d90
  - cosa.repo.doc_lint.burn_down.build_pairs@45fc912f6a
  - cosa.repo.doc_lint.burn_down.comments_of@77c84f3089
  - cosa.repo.doc_lint.burn_down.docstrings_by_name@0a1689321d
  - cosa.repo.doc_lint.burn_down.missing_count@96a9a40657
  - cosa.repo.doc_lint.burn_down_rewrite.rewrite_one@fd54c0c776
  - cosa.repo.doc_lint.burn_down_rewrite.folder_refusal@dbcef88ac4
  - cosa.repo.doc_lint.burn_down_rewrite.reply_code@06f461ff06
  - cosa.repo.doc_lint.burn_down_rewrite.refusal_for@f7d4cac4af
---
# Doc-lint burn-down checks

A burn-down seat rewrites docstrings in a repo it does not own. Each batch changes docstrings, loses none and drops no claim. These checks run on the batch before any commit. Contract items are compared by [[doc-lint-contract-diff]].

## The five checks
Run `python -m cosa.repo.doc_lint.burn_down <check> ...` with `LUPIN_ROOT` and `PYTHONPATH` set to the Lupin checkout whose linters apply. `main` dispatches, and returns 2 with the usage line for an unknown check.
- `lint_check` (`lint`) lints another repo's docstrings with Lupin's linter and word list. The base `ALL` lints whole files; a commit lints the lines changed since it.
- `docs_only_check` (`docs-only`) allows only docstring changes: it refuses comment edits, other code changes and files outside the scope.
- `missing_check` (`missing`) refuses a batch where a file's count of undocumented definitions rose, or where a `--zero` file is not at 0.
- `pairs_check` (`pairs`) writes the judge's before and after pairs. It writes nothing when a docstring is gone from the new side.
- `verdict_check` (`verdict`) passes the judge's report only when every planted pair was caught and nothing else was flagged.
- `build_pairs` pairs each changed docstring with its old text and plants two pairs with a dropped claim. A new docstring never becomes a pair.
- `docstrings_by_name` keys docstrings by qualified name, the module's as `<module>`. `comments_of` lists a source's comments in order. `missing_count` counts functions and classes with no docstring.

## Rewriting one file with a model
`python -m cosa.repo.doc_lint.burn_down_rewrite <model> <file> <findings> <out> <rules>` sends a file to a model through agy ([[doc-lint-model-transport]]).
- `rewrite_one` writes the reply to the out path it is given. Nothing checks that path, so an out path naming the original overwrites it. It returns 1 on an unsafe folder or an unsafe reply.
- `folder_refusal` allows only an empty working folder inside no git repository.
- `reply_code` takes the fenced block of the reply, or the whole reply.
- `refusal_for` allows a rewrite only when the code without docstrings and every comment are unchanged.
