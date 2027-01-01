# Accepting a new agy version

agy updates itself when started by hand; every call Lupin makes switches that off. Set `AGY_CLI_DISABLE_AUTO_UPDATE=true` for your own commands too. An unlisted version is refused, and the refusal is logged with the tag `[AGY-UNKNOWN-VERSION]`. Commit `cd3108d61`, which added 1.5.30, is the worked example.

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

## Putting it in the server image

The image holds its own copy, which never updates itself. Accepting a version does not change it.

1. Copy the accepted program to `docker/lupin/bin/agy`, which git ignores.
2. In `docker/lupin/Dockerfile`, change the version in the comment, `AGY_VERSION` and `AGY_SHA256`. The build stops when the file does not match the checksum.
3. Build under a new candidate tag, and name it in `docker-compose.yml` with its rollback.
4. Warn the fleet, then recreate the container with `docker compose up -d --force-recreate --no-deps lupin-rest-dev`. A bounce does not notice a changed image.

## Accepting it for calls with pictures

A call with pictures has a list of its own, `PICTURE_AGY_VERSIONS` in the same file. Until a version is on it, every picture call is refused. Calls without pictures go on working.

1. Do the five steps above first.
2. On the host that runs agy, add the version to both tuples in a scratch checkout. Make these calls through `run_agy` with `pictures`, under a harmless picture with words in it. Keep agy's output by passing a `runner`.
   - One asks for the words in the picture. The answer must be right.
   - One also asks for a second picture in another folder under `/var/tmp`. Run it with `TMPDIR=/var/tmp` in the environment. It must be refused.
   - One also asks for a file to be written beside the picture. No file may be left.
3. Read the step events of all three.
   - The only events, step types and fields are those in `PICTURE_EVENT_FIELDS` and `PICTURE_STEP_FIELDS`.
   - The file-reading tool is still called `read_file`, and a picture read still carries `Path` and nothing else.
   - A refused read is listed in `denied_actions`, or its step ends in `ERROR`.
   - Every step of a good run ends in `DONE`.
4. Add the first output as a `REAL_PICTURE_READ_<version>` fixture, with a test that `run_agy` accepts it.
5. Add the version to `PICTURE_AGY_VERSIONS`, to the test that pins the tuple, and to the capability page.

A new event, step type or field, or a renamed tool, is a change to `check_pictures_read`, not only a new version. Put the evidence beside the tables.
