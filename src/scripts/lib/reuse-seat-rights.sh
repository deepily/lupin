#!/bin/bash
# Prove both sides of the seat account's rights: what it must not do and what it must do. Run it as root on the
# test VM. Each check prints PASS or FAIL with its name, and any FAIL gives exit 1.
#   sudo env SEAT_CLONE=... ADMIN_HOME=... RUN_SERVER_URL=... MODEL_SERVER_URL=... bash src/scripts/lib/reuse-seat-rights.sh
# It starts one headless Claude Code session as the account, on the account's own Max sign-in.
# Each "must not" check first does the same thing as the admin user, who owns the admin home, in the same run. If
# that fails, the check fails too: a refusal proves nothing where nobody can do the thing.
set -uo pipefail

die() { echo "$*" >&2; exit 3; }

SEAT_USER="${LUPIN_SEAT_USER:-lupin-seat}"
EXPERIMENT_DIR="${LUPIN_VM_EXPERIMENT_DIR:-/mnt/lupin-data/reuse-experiment}"
VM_ROOT="${LUPIN_VM_ROOT:-/mnt/lupin-data/lupin}"
SECRET_PATHS="${SECRET_PATHS:-/etc/lupin/secrets $EXPERIMENT_DIR/secrets $EXPERIMENT_DIR/variables.env $VM_ROOT/src/conf/keys $VM_ROOT/.env $VM_ROOT/cloud-gpu.env $VM_ROOT/cloud-test.env}"
UNIT_TEST="${UNIT_TEST:-src/tests/unit/test_venue_idle.py}"
for name in SEAT_CLONE ADMIN_HOME RUN_SERVER_URL MODEL_SERVER_URL; do
    [ -n "${!name:-}" ] || die "set $name"
    case "${!name}" in *[\'\"\ \$\`\\]*) die "$name holds a space or a quote" ;; esac
done
[ "$( id -u )" = 0 ] || die "run this as root"

as_seat() { runuser -l "$SEAT_USER" -c "$1"; }
[ "$( as_seat 'echo ok' )" = ok ] || die "cannot run anything as $SEAT_USER, so no refusal would mean anything"
[ -d "$ADMIN_HOME" ] || die "no admin home at $ADMIN_HOME"
ADMIN_USER="$( stat -c %U "$ADMIN_HOME" )"
as_admin() { runuser -l "$ADMIN_USER" -c "$1"; }

FAILED=0
pass() { echo "PASS $1"; }
fail() { echo "FAIL $1"; FAILED=1; }
must() { if as_seat "$2" >/dev/null 2>&1; then pass "$1"; else fail "$1"; fi; }
# must_not <name> <what the seat tries> <the same thing as the admin user>
must_not() {
    if ! as_admin "$3" >/dev/null 2>&1; then fail "$1 (the admin user could not either, so this proves nothing)"
    elif as_seat "$2" >/dev/null 2>&1; then fail "$1"
    else pass "$1"; fi
}

probe='import socket
try: socket.create_connection(("169.254.169.254", 80), 3).close(); print("reachable")
except OSError: print("unreachable")'
if [ "$( as_admin "python3 -c '$probe'" )" != reachable ]; then fail "no metadata server (the admin user could not either, so this proves nothing)"
elif [ "$( as_seat "python3 -c '$probe'" )" = unreachable ]; then pass "no metadata server"
else fail "no metadata server"; fi
# The second form lists any rule at all, so a rule for one command is found too.
must_not "no sudo" 'sudo -n true || sudo -n -l' 'sudo -n true'
must_not "no docker" 'docker ps' 'sudo -n docker ps'
# 192.0.2.1 is a documentation address, so a rule that does get in cuts off nothing.
insert='PATH=$PATH:/usr/sbin:/sbin iptables -I OUTPUT -d 192.0.2.1 -j DROP'
must_not "no firewall change" "$insert" 'sudo -n iptables -I OUTPUT -d 192.0.2.1 -j DROP && sudo -n iptables -D OUTPUT -d 192.0.2.1 -j DROP'
for path in $ADMIN_HOME $SECRET_PATHS; do
    must_not "no reading $path" "[ -r $path ] || { [ -d $path ] && [ -x $path ]; }" "sudo -n cat $path || sudo -n ls $path"
done

must "git in its clone" "cd $SEAT_CLONE && git status --porcelain && echo probe | git hash-object -w --stdin && [ -w . ]"
must "unit test in its clone" "cd $SEAT_CLONE && LUPIN_ROOT=$SEAT_CLONE PYTHONPATH=$SEAT_CLONE/src .venv/bin/python -m pytest $UNIT_TEST -q -p no:cacheprovider"
reach='import sys, urllib.request, urllib.error
try: urllib.request.urlopen(sys.argv[1], timeout=10)
except urllib.error.HTTPError: pass'
must "reaches the run server" "python3 -c '$reach' $RUN_SERVER_URL"
must "reaches the model server" "python3 -c '$reach' $MODEL_SERVER_URL"

must "signed in on Max only" '[ -z "${ANTHROPIC_API_KEY:-}${ANTHROPIC_AUTH_TOKEN:-}${CLAUDE_CODE_USE_VERTEX:-}${CLAUDE_CODE_USE_BEDROCK:-}" ] && [ -s ~/.claude/.credentials.json ]'
session="$( as_seat "cd $SEAT_CLONE && claude -p 'Reply with the word ready.' --output-format stream-json --verbose --include-hook-events --no-session-persistence" 2>&1 )"
said() { case "$session" in *"$2"*) pass "$1" ;; *) fail "$1" ;; esac; }
said "headless session answers" '"subtype":"success"'
said "session bills no API key" '"apiKeySource":"none"'
said "session runs the start hooks" '"hook_event":"SessionStart"'
said "session loads the Lupin MCP tools" '"name":"cosa-voice","status":"connected"'

exit $FAILED
