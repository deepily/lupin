---
capability: documentation-backlog
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.doc_lint.backlog.main@20338fde40
  - cosa.repo.doc_lint.backlog.lint_findings@5e06361d9c
  - cosa.repo.doc_lint.backlog.count_missing@60b33f8458
  - cosa.repo.doc_lint.backlog.read_measured_commit@4025479398
---
# Measuring a repo's documentation backlog
`python -m cosa.repo.doc_lint.backlog <checkout>` (`main`) prints docstring and Markdown findings by rule (`lint_findings`) and missing docstrings (`count_missing`) at a named commit (`read_measured_commit`). It writes nothing and calls no model. Exits: 0 measured, 2 could not measure.
- Test files and `rnd` folders are not counted, and the Markdown count ignores the repo's scope file.
- Used before the gates of [[code-health-onboarding]] block.
