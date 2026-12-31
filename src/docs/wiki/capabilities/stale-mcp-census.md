---
capability: stale-mcp-census
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - scripts.stale_mcp_check.mcp_launch@5006b9d8a2
  - scripts.stale_mcp_check.resolve_modules@4569bc7a4f
  - scripts.stale_mcp_check.git_output@7ff4b32856
  - scripts.stale_mcp_check.content_unchanged_since@eaafe6aef7
  - scripts.stale_mcp_check.census@2173e22cd6
  - scripts.stale_mcp_check.format_epoch@1fa286a811
  - scripts.stale_mcp_check.render_text@8b59428eb6
  - scripts.stale_mcp_check.exit_code@24325b391f
  - scripts.stale_mcp_check.main@64809cb237
---
# Stale MCP check: census and exit codes

A process is stale when a watched module's content changed after it started. Modules are resolved the way that process would import them, and a module found nowhere is reported unresolved, never fresh. The process reading is on [[stale-mcp-process-reading]].

## Finding the launch
- `mcp_launch` decides whether an argument list launches the MCP. A python interpreter whose script is `cosa_voice_mcp.py`, or whose `-m` module is `lupin_mcp.cosa_voice_mcp`, counts.
- The name inside a longer argument, or as an argument to another program, does not count. Interpreter options are skipped, and `-W`, `-X` and `--check-hash-based-pycs` take a value.
- `resolve_modules` finds the file each watched module would load from. It searches that process's `PYTHONPATH`, then the script's own `src` tree, then its `LUPIN_ROOT`. The first existing file wins.

## Census
- `census` measures every live MCP process against the files it loaded. It excludes itself and its ancestors, and skips a process that exits mid-census.
- A record is stale only if a resolved module changed after the process started: its mtime is later, and `content_unchanged_since` cannot show the same content. The pair of process id and start ticks names one process across runs. The derived start time drifts, so it is never a key.
- `content_unchanged_since` compares the file's blob with the one the checkout's HEAD held at the start, read from the reflog through `git_output`. A rewrite with the same bytes is therefore not stale. When git cannot answer, the newer mtime decides.
- The start content comes from git, so an uncommitted edit loaded at the start and later put back reads as fresh.
- A changed file does not prove the process imported the change. The check flags anyway, as the safe side.

## Output
- `format_epoch` renders an epoch in the app's time zone. When it cannot read the zone, it gives UTC and says so.
- `render_text` prints the denominator first, then each stale process with its pane, session, working directory and newer modules. It prints the remedy only when something is stale.
- `exit_code` returns 1 for any stale record, else 2 for any unresolved module, else 0.
- `main` runs the census and prints text, or JSON with `--json`. It returns 2 if `/proc` cannot be read.
- The remedy is a seat restart. A clear does not reload the MCP.
