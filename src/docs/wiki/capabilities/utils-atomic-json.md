---
capability: utils-atomic-json
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.utils.atomic_json.load_json_section@2f34252d1b
  - cosa.utils.atomic_json.write_json_atomic@f58d739b25
  - cosa.utils.atomic_json.write_bytes_atomic@21f7894d0a
  - cosa.utils.atomic_json.load_json_dict@33b46df3c0
---
# Atomic file writers and JSON readers

Helpers shared by the arbiter and the process explainer to write a file whole and read JSON back. The hook library keeps its own copies, because a hook must not import `cosa`.

## What it does
- `write_json_atomic( path, data, indent, trailing_newline, sort_keys, fsync )` writes `data` to a temp file in the same folder, then renames it over the target. A reader sees the old file or the new one. `indent` gives indented JSON, and `trailing_newline` adds one newline after it. `sort_keys` writes every object's keys in sorted order, so equal data gives equal bytes.
- `write_bytes_atomic( path, content, keep_mode, fsync )` does the same for bytes, and `write_json_atomic` writes through it. `keep_mode=True` keeps an existing file's permissions.
- The temp name carries the writer's pid and a uuid, so two writers never share one.
- `fsync=True` flushes the temp file to disk before the rename. The cron switch record and the skeleton crew record use it.
- It creates the parent folder when missing. A value that JSON cannot encode is written as its `str()`.
- `load_json_section( path, key )` returns the dict stored under a top-level key.
- `load_json_dict( path, default )` returns the whole dict in a file whose top level is an object. The job alert watcher and the librarian tick read their state files with it. Pass `default=None` to get `None` instead of `{}` when the file cannot be read.

## Don't
- Don't use `load_json_section` or `load_json_dict` to tell a missing file from an empty one. Both give `{}`, unless `load_json_dict` is given a default.

## Invariants
- `load_json_section` never raises. A missing or unreadable file, bad JSON, a non-object file or a non-dict value gives `{}`. `load_json_dict` never raises either: an absent or unreadable file, bad JSON or a non-object top level gives `{}`, or the `default` when one is passed.
- `write_json_atomic` never swallows an `OSError`. It serialises first, so an unserialisable value raises before any file exists. If the write or the rename fails it removes its temp file and re-raises.
