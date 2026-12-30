---
capability: util-shared-hooks-guard
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.utils.shared_hooks_guard.SharedHooksGuard@a84a3c0a5f
  - cosa.utils.shared_hooks_guard.find_hooks_dirs@d304943add
  - cosa.utils.shared_hooks_guard.install_guard@7848cacecd
  - cosa.utils.shared_hooks_guard.list_changes@df8699df72
  - cosa.utils.shared_hooks_guard.take_snapshot@90c6a624a6
---
# The shared git hooks guard

Every worktree shares the main checkout's hooks folder. A test that runs git in the real tree can copy a hook there, and every later checkout runs it. This pytest plugin fails such a run. `src/conftest.py` installs it.

## What it does
- `find_hooks_dirs( start )` returns the common git folder's hooks and the folder `core.hooksPath` names, if different. It drops `GIT_` variables first.
- `take_snapshot( folders )` records each entry's mode, size, modification time and link target, without following links.
- `list_changes( before, after )` returns sorted `new`, `changed` and `removed` lines.
- `SharedHooksGuard` takes a snapshot when it is made and compares at session finish. A difference turns exit status 0 or 5 into 1.
- Its terminal summary always says what it watched. With no repository it says it is not watching.
- `install_guard( pluginmanager, start )` registers the plugin once.

## Don't
- Don't read a failure as proof your test wrote the hook. Another process on the repository can also write there.
- Don't expect it to stop the write. It only reports it.
