#!/bin/bash
# Bring the host's tool venv to the claude-agent-sdk version the checkout pins (row 65cf5aec, item 1).
#
# Usage: sync-host-sdk-pin.sh <pyproject.toml> [venv]
#
# The venv is the one the voice server and the cron jobs run under: $LUPIN_CC_VENV, or ~/.venv-lupin-mcp.
# Only claude-agent-sdk is installed. The venv is never created here: install-voice does that.
#
# Exit: 0 at the pin; 1 still not at the pin after installing; 2 no single pin (nothing changed); 3 no venv.
set -uo pipefail

pyproject="${1:?usage: sync-host-sdk-pin.sh <pyproject.toml> [venv]}"
venv="${2:-${LUPIN_CC_VENV:-$HOME/.venv-lupin-mcp}}"
py="$venv/bin/python"
# shellcheck source=preflight-vm-lib.sh
. "$( dirname "${BASH_SOURCE[0]}" )/preflight-vm-lib.sh"

[ -x "$py" ] || { echo "sync-host-sdk-pin: no python at $py; from the dev box: src/scripts/lupin-vm.sh install-voice" >&2; exit 3; }
want="$( pfv_pinned_version "$pyproject" claude-agent-sdk )" \
    || { echo "sync-host-sdk-pin: no single claude-agent-sdk==<version> line in $pyproject; nothing changed" >&2; exit 2; }
installed() { "$py" -c 'import importlib.metadata as m; print( m.version( "claude-agent-sdk" ) )' 2>/dev/null; }

had="$( installed )"
if [ "$had" = "$want" ]; then echo "sync-host-sdk-pin: claude-agent-sdk is already $want"; exit 0; fi
echo "sync-host-sdk-pin: claude-agent-sdk is '${had:-not installed}', the pin is $want; installing"

# A deploy's ssh shell is not a login shell, so uv's folder is not on its PATH.
PATH="$PATH:$HOME/.local/bin"
if command -v uv >/dev/null 2>&1; then uv pip install --python "$py" "claude-agent-sdk==$want"
else "$py" -m pip install --quiet "claude-agent-sdk==$want"
fi

# Read it back: an installer can exit 0 and leave the old version.
now="$( installed )"
[ "$now" = "$want" ] || { echo "sync-host-sdk-pin: claude-agent-sdk is still '${now:-not installed}', not $want" >&2; exit 1; }
echo "sync-host-sdk-pin: claude-agent-sdk is now $want"
