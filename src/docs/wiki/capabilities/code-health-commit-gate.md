---
capability: code-health-commit-gate
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - code_health.gate.scope_file_of@b09ebc3a55
  - code_health.gate.markdown_keep@e6846c20d5
  - code_health.gate.main@b0c1f6032a
---
# Code-health commit gate

The cheap commit gate that runs inside a repository Lupin onboarded. It lints the staged Dart and Markdown lines with Lupin's own rule modules. Lupin's own gate is [[doc-lint-gate]].

## What it does
- The hook `src/code_health/hooks/pre-commit-chain.sh` runs `python3 -m code_health.gate` with the repository root and the Lupin checkout that holds the script.
- `main` runs the Dart and Markdown linters through `cli.run_linter --staged --strict`, each over the staged files of its kind. A kind with no staged file is not run.
- The word list comes from the Lupin checkout, because the onboarded repo has none.
- A Markdown line with a `doc-lint: waive` marker is dropped.
- `scope_file_of` reads the repo's `external repo <name> markdown scope file` setting from the Lupin checkout's INI file on disk. A blank, absent or twice-defined key gives None.
- `markdown_keep` reads that scope file as `HEAD` has it and holds findings to its page classes. With no scope file every page is a reference page.

## Exit codes and the hook
- `main` returns 0 with no finding on a staged line, 3 with findings printed, and 2 when it could not check.
- The pre-commit hook refuses the commit only on 3. Any other non-zero exit lets the commit through and prints that nothing was enforced.
- `pre-push-chain.sh` has no gate yet. It says so on every push and exits 0.

## Don't
- Don't read a commit that went through as checked. Look for the line saying nothing was enforced.
- Don't expect `code_health` to stand alone. Its pyproject notes that an install still needs a Lupin checkout's `src` on the import path.
