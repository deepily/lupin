---
capability: reuse-plugin
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_mcp_server.apply_config_block@1a0c706580
---
# Reuse plugin

Another repo gets the reuse tools of [[reuse-search-tools]] and [[reuse-record-search]] from the `lupin-reuse` Claude Code plugin. It also carries the `reuse-reviewer` skill.

## Where it lives
- The plugin is the folder `plugins/lupin-reuse/`, with its manifest in `.claude-plugin/plugin.json`.
- The marketplace that lists it is `.claude-plugin/marketplace.json` at the repo root. Claude Code copies only the plugin's folder into its cache, not the repo.
- The skill's folder is in the plugin. `.claude/skills/reuse-reviewer` is a symlink to it, so a Lupin seat still loads it.

## The server
- It runs `python -m lupin_mcp.reuse_mcp_server` from the venv of the Lupin checkout that `LUPIN_ROOT` names.
- `LUPIN_ROOT` must be exported in the shell that starts Claude Code, because the manifest expands it.
- The server reads `LUPIN_MCP_CONFIG_BLOCK` from the shell itself (`apply_config_block`), as `install-cosa-voice.sh` does; the manifest does not pass it. Unset or empty, it is `Lupin:+Development`.
- Lupin seats do not install it. The voice server registers the same five tools.
- `root` defaults to the session's own folder. A repo with no index answers `UNCERTAIN_READ_SOURCE` with `NOT_LUPIN_TREE`.

## Installing it
- `claude plugin marketplace add <lupin checkout> --scope local`, then `claude plugin install lupin-reuse@lupin --scope local`, from inside the repo.
- `claude plugin validate --strict plugins/lupin-reuse` checks the manifest.
