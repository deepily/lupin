---
capability: code-health-commit-gate
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - code_health.gate.scope_file_of@dcdfcd9a59
  - code_health.gate.markdown_keep@e6846c20d5
  - code_health.gate.main@698a824224
  - code_health.gate.settings_of@e53483bc67
  - code_health.gate.python_findings@38ff3539f8
  - code_health.gate.check_python@f98c7e2c14
---
# Code-health commit gate

The cheap commit gate that runs inside a repository Lupin onboarded. It lints the staged Dart, Markdown and Python docstring lines with Lupin's own rule modules. Lupin's own gate is [[doc-lint-gate]].

## What it does
- The hook `src/code_health/hooks/pre-commit-chain.sh` runs `code_health.gate` with the repository root and the Lupin checkout that holds the script.
- It uses the first Python that can load the gate: the checkout's `.venv`, the voice tools venv, then `python3`.
- `main` runs the Dart and Markdown linters through `cli.run_linter --staged --strict`, each over the staged files of its kind. A kind with no staged file is not run.
- `check_python` runs `python_findings` (the docstring linter less its waived lines) on staged `.py` lines. It also asks `docstring_presence.missing_docstrings` for each new function or class with no docstring. The repo's index settings decide which files.
- `settings_of` reads the repo's settings from the Lupin checkout's INI file on disk.
- The word list comes from the Lupin checkout, because the onboarded repo has none.
- A Markdown line with a `doc-lint: waive` marker is dropped.
- `scope_file_of` reads the repo's `external repo <name> markdown scope file` setting from the Lupin checkout's INI file on disk. A blank, absent or twice-defined key gives None.
- `markdown_keep` reads that scope file as `HEAD` has it and holds findings to its page classes. With no scope file every page is a reference page.

## Exit codes and the hook
- `main` returns 0 with no finding on a staged line, 3 with findings printed, and 2 when it could not check.
- The pre-commit hook passes the commit only on 0. Every other exit refuses it.
- With no Python that can load the gate, the hook refuses and names each one it tried.
- `pre-push-chain.sh` has no gate yet. It says so on every push and exits 0.

## Don't
- Don't read a refusal that says nothing was checked as a finding. Fix the cause it names.
- Don't expect `code_health` to stand alone. Its pyproject notes that an install still needs a Lupin checkout's `src` on the import path.
