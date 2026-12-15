# Accepting a new agy version

agy updates itself. An unlisted version is refused, and the refusal is logged with the tag `[AGY-UNKNOWN-VERSION]`. Commit `cd3108d61`, which added 1.5.30, is the worked example.

1. On the host that runs agy, make two calls from an empty scratch folder, with the default agent. Pass `LOCKDOWN_SETTINGS`.
   - One prompt asks for the single word `pong`.
   - One prompt asks for a `write_file`.
   - `build_argv` and `build_stdin` return the command and the input line.
2. Check both outputs.
   - The `init` event reports the permission mode `strict`.
   - The event and result shapes match those of the last version.
   - The write is listed in `denied_actions`, and no file was left.
3. Add the two outputs as `REAL_STDOUT_<version>` and `REAL_DENIED_<version>` fixtures, with their tests.
   - The file is `src/cosa/tests/unit/orchestration/agy/test_runtime.py`.
   - Shorten only the tool lists of the `init` events.
4. Add the version to `KNOWN_AGY_VERSIONS` in `src/cosa/orchestration/agy/runtime.py`.
5. Add it to the version lists in that module's docstring and in `src/docs/wiki/capabilities/agy-runtime.md`.
