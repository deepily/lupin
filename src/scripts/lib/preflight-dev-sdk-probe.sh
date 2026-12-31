#!/bin/bash
# Warn when the dev venv's claude-agent-sdk is not the version pyproject.toml pins (row 65cf5aec, item 2).
#
# A raised pin reaches the container image through a rebuild and reaches the host venv through nothing.
# This only reads; the command it names does the install.

# shellcheck source=preflight-vm-lib.sh
. "$( dirname "${BASH_SOURCE[0]}" )/preflight-vm-lib.sh"

# Requires:
#   - $1 = a checkout holding pyproject.toml and .venv; say_ok, say_warn and remedy come from the caller
# Ensures:
#   - says OK at the pin; otherwise warns, with the install command when the version differs
#   - installs nothing and always returns 0
probe_dev_sdk() {
    local root="$1" pin got
    pin="$( pfv_pinned_version "$root/pyproject.toml" claude-agent-sdk )" || {
        say_warn "$root/pyproject.toml names no single claude-agent-sdk pin, so the dev venv was not compared"; return 0; }
    if [ ! -x "$root/.venv/bin/python" ]; then say_warn "$root has no venv to read, so its claude-agent-sdk was not compared"; return 0; fi
    got="$( "$root/.venv/bin/python" -c 'import importlib.metadata as m; print( m.version( "claude-agent-sdk" ), end="" )' 2>/dev/null || true )"
    if [ "$got" = "$pin" ]; then say_ok "dev venv claude-agent-sdk is at the pin, $pin"; return 0; fi
    say_warn "dev venv claude-agent-sdk is ${got:-not installed}, pyproject.toml pins $pin"
    remedy "bash $root/src/scripts/lib/sync-host-sdk-pin.sh $root/pyproject.toml $root/.venv"
    return 0
}
