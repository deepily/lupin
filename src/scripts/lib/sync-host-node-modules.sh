#!/bin/bash
# Fill a host checkout's node_modules from its lock file (row 65cf5aec, item 8).
#
# Usage: sync-host-node-modules.sh <checkout>
#
# The builder's duplicate check runs jscpd from this folder on the VM host. npm ci runs as the user who owns
# the checkout, so nothing in it ends up owned by root or by the deploying user.
#
# Exit: 0 filled; 1 npm ci failed or left no jscpd; 3 no usable Node on this host (the install is printed).
set -uo pipefail

tree="${1:?usage: sync-host-node-modules.sh <checkout>}"
# shellcheck source=preflight-vm-lib.sh
. "$( dirname "${BASH_SOURCE[0]}" )/preflight-vm-lib.sh"

state="$( pfv_node_status "$tree" )"
case "$state" in
    MISSING|OLD:*) echo "sync-host-node-modules: Node is ${state/OLD:/too old: }; on this host run: $( pfv_node_install_command )" >&2; exit 3 ;;
esac

owner="$( stat -c '%u:%g' "$tree" )"
npm_home="$( mktemp -d -t npm-home.XXXXXX )"
run=( env "HOME=$npm_home" npm ci --ignore-scripts --no-audit --no-fund )
if [ "${owner%%:*}" != "$( id -u )" ]; then
    sudo chown "$owner" "$npm_home"
    run=( sudo setpriv "--reuid=${owner%%:*}" "--regid=${owner##*:}" --clear-groups "${run[@]}" )
    trap 'sudo rm -rf "$npm_home"' EXIT
else
    trap 'rm -rf "$npm_home"' EXIT
fi

( cd "$tree" && "${run[@]}" ) || { echo "sync-host-node-modules: npm ci failed in $tree" >&2; exit 1; }
[ -x "$tree/node_modules/.bin/jscpd" ] || { echo "sync-host-node-modules: npm ci left no node_modules/.bin/jscpd in $tree" >&2; exit 1; }
echo "sync-host-node-modules: node_modules in $tree matches its lock file"
