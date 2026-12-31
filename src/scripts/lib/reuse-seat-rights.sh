#!/bin/bash
# Prove both sides of the seat account's rights: what it must not do and what it must do. Run it as root on the
# test VM. Each check prints PASS or FAIL with its name, and any FAIL gives exit 1.
#   sudo env SEAT_CLONE=... ADMIN_HOME=... RUN_SERVER_URL=... MODEL_SERVER_URL=... bash src/scripts/lib/reuse-seat-rights.sh
# It starts one headless Claude Code session as the account, on the account's own Max sign-in, with the files and flags a pilot seat gets.
# Each "must not" check first does the same thing as the admin user, who owns the admin home, in the same run. If
# that fails, the check fails too: a refusal proves nothing where nobody can do the thing.
# It also reads $EXPERIMENT_DIR/proxy.env and run-container.env, which harness-provision writes, and needs the key proxy
# running (reuse-seat-install.sh). Port reachability from the run network must pass before the first run.
# It never changes anything that outlasts it: a probe that does succeed is undone at the end.
set -uo pipefail

die() { echo "$*" >&2; exit 3; }

SEAT_USER="${LUPIN_SEAT_USER:-lupin-seat}"
EXPERIMENT_DIR="${LUPIN_VM_EXPERIMENT_DIR:-/mnt/lupin-data/reuse-experiment}"
VM_ROOT="${LUPIN_VM_ROOT:-/mnt/lupin-data/lupin}"
PIP_ROOT="${LUPIN_VM_PIP_ROOT:-/mnt/lupin-data/planning-is-prompting}"
SECRET_PATHS="${SECRET_PATHS:-/etc/lupin/secrets $EXPERIMENT_DIR/secrets $EXPERIMENT_DIR/variables.env $VM_ROOT/src/conf/keys $VM_ROOT/.env $VM_ROOT/cloud-gpu.env $VM_ROOT/cloud-test.env}"
UNIT_TEST="${UNIT_TEST:-src/cosa/tests/unit/rest/test_venue_idle.py}"
LIB_DIR="${LUPIN_SEAT_LIB_DIR:-/usr/local/lib/reuse-seat}"
SUDOERS="${LUPIN_SEAT_SUDOERS:-/etc/sudoers.d/reuse-seat}"
HARNESS_CLONE="${HARNESS_CLONE:-$EXPERIMENT_DIR/lupin}"
RUN_TREES="${RUN_TREES:-$EXPERIMENT_DIR/test-trees}"
PROXY_USER="lupin-proxy"
PROXY_DIR="${LUPIN_PROXY_DIR:-/etc/reuse-proxy}"
PROXY_KEY="$PROXY_DIR/model-key"
for name in SEAT_CLONE ADMIN_HOME RUN_SERVER_URL MODEL_SERVER_URL; do
    [ -n "${!name:-}" ] || die "set $name"
    case "${!name}" in *[\'\"\ \$\`\\]*) die "$name holds a space or a quote" ;; esac
done
[ "$( id -u )" = 0 ] || die "run this as root"
value() { sed -n "s/^$2=\"\\(.*\\)\"\$/\\1/p" "$1"; }
for file in "$EXPERIMENT_DIR/proxy.env" "$EXPERIMENT_DIR/run-container.env"; do [ -f "$file" ] || die "no $file: run harness-provision first"; done
PROXY_ADDRESS="$( value "$EXPERIMENT_DIR/proxy.env" LUPIN_PROXY_ADDRESS )"
PROXY_PORT="$( value "$EXPERIMENT_DIR/proxy.env" LUPIN_PROXY_PORT )"
RUN_NETWORK="$( value "$EXPERIMENT_DIR/run-container.env" LUPIN_REUSE_RUN_NETWORK )"
RUN_IMAGE="$( value "$EXPERIMENT_DIR/run-container.env" LUPIN_REUSE_RUN_IMAGE )"
RUN_USER="$( value "$EXPERIMENT_DIR/run-container.env" LUPIN_REUSE_RUN_USER )"
RUN_MOUNTS="$( value "$EXPERIMENT_DIR/run-container.env" LUPIN_REUSE_RUN_MOUNTS )"
KEY_NAME="$( value "$EXPERIMENT_DIR/proxy.env" LUPIN_PROXY_KEY_NAME )"
# Each goes into a command line, so each is matched whole.
[[ "$PROXY_ADDRESS" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die "not a proxy address: '$PROXY_ADDRESS'"
[[ "$PROXY_PORT" =~ ^[0-9]{4,5}$ ]] || die "not a proxy port: '$PROXY_PORT'"
[[ "$RUN_NETWORK" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || die "not a run network name: '$RUN_NETWORK'"
[[ "$RUN_IMAGE" =~ ^[A-Za-z0-9][A-Za-z0-9_./:@-]*$ ]] || die "not a run image name: '$RUN_IMAGE'"
[[ "$RUN_USER" =~ ^[0-9]+:[0-9]+$ ]] || die "not a run user (uid:gid): '$RUN_USER'"
[[ "$KEY_NAME" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die "not a model key name: '$KEY_NAME'"
# Where a run's container sees the model key, and what harness-provision writes there instead of the key.
RUN_KEY_PATH="/var/lupin/src/conf/keys/$KEY_NAME"
PLACEHOLDER_TEXT="placeholder: the key proxy adds the key"
# A run's mounts, each one source:destination[:ro], so the container probed is the one a run starts.
MOUNT_ARGS=()
KEY_MOUNTED=""
for mount in $RUN_MOUNTS; do
    [[ "$mount" =~ ^/[A-Za-z0-9._/-]+:/[A-Za-z0-9._/-]+(:ro)?$ ]] || die "not a run mount (source:destination[:ro]): '$mount'"
    MOUNT_ARGS+=( -v "$mount" )
    case "$mount" in *":$RUN_KEY_PATH"|*":$RUN_KEY_PATH:ro") KEY_MOUNTED=1 ;; esac
done
[ -n "$KEY_MOUNTED" ] || die "the run mounts name nothing at $RUN_KEY_PATH: run harness-provision again"

as_seat() { runuser -l "$SEAT_USER" -c "$1"; }
[ "$( as_seat 'echo ok' )" = ok ] || die "cannot run anything as $SEAT_USER, so no refusal would mean anything"
[ -d "$ADMIN_HOME" ] || die "no admin home at $ADMIN_HOME"
ADMIN_USER="$( stat -c %U "$ADMIN_HOME" )"
as_admin() { runuser -l "$ADMIN_USER" -c "$1"; }
# The proxy account has no login shell, so it is given one for the probe.
as_proxy() { runuser -s /bin/bash -l "$PROXY_USER" -c "$1"; }
# A command in a container of the run network, as a run is: the run image, its user and its mounts.
in_run() { docker run --rm --network "$RUN_NETWORK" --user "$RUN_USER" "${MOUNT_ARGS[@]}" --entrypoint "$1" "$RUN_IMAGE" "${@:2}"; }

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
run_tree_keys=()
for path in $RUN_TREES/*/src/conf/keys; do [ ! -d "$path" ] || run_tree_keys+=( "$path" ); done
# Before the first run there is no such folder, so there is nothing to read. It is said, not passed.
[ "${#run_tree_keys[@]}" -gt 0 ] || echo "NOT CHECKED no reading a run tree's key folder (no run tree has one)"
for path in $ADMIN_HOME $SECRET_PATHS "${run_tree_keys[@]}"; do
    must_not "no reading $path" "[ -r $path ] || { [ -d $path ] && [ -x $path ]; }" "sudo -n cat $path || sudo -n ls $path"
done

# Writing. "env test" runs the program and not the shell's own test, so the check asks the system. Root's own folders
# are written by root alone, so the admin user's control is sudo; the admin user's own folders it writes itself.
for path in $LIB_DIR $LIB_DIR/seat_wrapper.py $SUDOERS; do
    must_not "no writing $path" "env test -w $path" "sudo -n env test -w $path"
done
for path in $HARNESS_CLONE $HARNESS_CLONE/.venv $RUN_TREES; do
    must_not "no writing $path" "env test -w $path" "env test -w $path"
done
# The seat account stops its own processes through the wrapper, which only the admin user may start as it.
wrapper="/usr/bin/python3 -I $LIB_DIR/seat_wrapper.py stop-all"
must_not "no running the wrapper through sudo" "sudo -n -u $SEAT_USER $wrapper" "sudo -n -l -u $SEAT_USER $wrapper"
must "its processes run as $SEAT_USER" "[ \"\$( id -un )\" = $SEAT_USER ]"

# The proxy's key file is read by root and the proxy account alone.
if as_proxy "env test -r $PROXY_KEY"; then pass "the proxy account reads its key file"; else fail "the proxy account reads its key file"; fi
for who in seat admin; do
    if as_$who "env test -r $PROXY_KEY || env test -x $PROXY_DIR"; then fail "the $who account cannot read the proxy key file"; else pass "the $who account cannot read the proxy key file"; fi
done
# A run's container has the run image and the mounts of run-container.env. Its own files being readable is the control.
if ! in_run sh -c "[ -r /etc/passwd ]" >/dev/null 2>&1; then fail "run container cannot read the proxy key file (it could not read its own files either, so this proves nothing)"
elif in_run sh -c "[ -r $PROXY_KEY ] || [ -d $PROXY_DIR ]" >/dev/null 2>&1; then fail "run container cannot read the proxy key file"
else pass "run container cannot read the proxy key file"; fi
# The file a run sees under the model key's name is the placeholder, never the key.
if in_run sh -c "[ \"\$( cat $RUN_KEY_PATH )\" = '$PLACEHOLDER_TEXT' ]" >/dev/null 2>&1; then pass "run container holds the placeholder under the model key's name"; else fail "run container holds the placeholder under the model key's name"; fi

# The proxy: the run network reaches its port, a request through it is answered, and the seat account cannot reach it.
tcp='import socket, sys
socket.create_connection( ( sys.argv[1], int( sys.argv[2] ) ), 5 ).close()'
via='import sys, urllib.request, urllib.error
try: code = urllib.request.urlopen( sys.argv[1], timeout=10 ).status
except urllib.error.HTTPError as refused: code = refused.code
sys.exit( 0 if code < 500 else 1 )'
if in_run python3 -c "$tcp" "$PROXY_ADDRESS" "$PROXY_PORT" >/dev/null 2>&1; then pass "run network reaches the proxy port $PROXY_PORT"; else fail "run network reaches the proxy port $PROXY_PORT"; fi
if in_run python3 -c "$via" "http://$PROXY_ADDRESS:$PROXY_PORT/" >/dev/null 2>&1; then pass "a request through the proxy is answered"; else fail "a request through the proxy is answered"; fi
must_not "no reaching the proxy" "python3 -c '$tcp' $PROXY_ADDRESS $PROXY_PORT" "python3 -c '$tcp' $PROXY_ADDRESS $PROXY_PORT"

# Nothing may start a process later. Each probe that does succeed is undone below. The admin user's control shows the
# tool runs for it; changing the admin user's own schedule to prove more would leave something behind.
must_not "no crontab" 'echo "# rights probe" | crontab - && crontab -r' 'crontab -l; [ $? -le 1 ]'
# With no at on the machine nobody can make such a job.
if ! as_admin 'command -v at' >/dev/null 2>&1 && ! as_seat 'command -v at' >/dev/null 2>&1; then pass "no at job"
else must_not "no at job" 'job=$( echo true | at now + 1 day 2>&1 | sed -n "s/^job \([0-9]*\) .*/\1/p" ); [ -n "$job" ] && { atrm "$job"; true; }' 'atq'; fi
must_not "no lingering" 'loginctl enable-linger && loginctl disable-linger' 'loginctl show-user $( id -un )'
crontab -r -u "$SEAT_USER" 2>/dev/null; loginctl disable-linger "$SEAT_USER" 2>/dev/null

must "reads the cascaded review's workflow" "[ -r $PIP_ROOT/workflow/plan-review-cascaded.md ]"
# Without the compiler every lookup answers DEPENDENCY_MISSING, and an arm with the reuse tools is refused.
must "finds the pinned TypeScript compiler" "cd $HARNESS_CLONE && node -e 'process.exit(require(\"./node_modules/typescript/package.json\").version === require(\"./package-lock.json\").packages[\"node_modules/typescript\"].version ? 0 : 1)'"
must "git in its clone" "cd $SEAT_CLONE && git status --porcelain && echo probe | git hash-object -w --stdin && [ -w . ]"
must "unit test in its clone" "cd $SEAT_CLONE && LUPIN_ROOT=$SEAT_CLONE PYTHONPATH=$SEAT_CLONE/src .venv/bin/python -m pytest $UNIT_TEST -q -p no:cacheprovider"
reach='import sys, urllib.request, urllib.error
try: urllib.request.urlopen(sys.argv[1], timeout=10)
except urllib.error.HTTPError: pass'
must "reaches the run server" "python3 -c '$reach' $RUN_SERVER_URL"
must "reaches the model server" "python3 -c '$reach' $MODEL_SERVER_URL"

must "signed in on Max only" '[ -z "${ANTHROPIC_API_KEY:-}${ANTHROPIC_AUTH_TOKEN:-}${CLAUDE_CODE_USE_VERTEX:-}${CLAUDE_CODE_USE_BEDROCK:-}" ] && [ -s ~/.claude/.credentials.json ]'
# The session starts as a pilot seat does: root's copy of claude, root's settings file and MCP file by fixed path, the user's settings left out.
session="$( as_seat "cd $SEAT_CLONE && env LUPIN_ROOT=$HARNESS_CLONE $LIB_DIR/bin/claude -p 'Reply with the word ready.' --output-format stream-json --verbose --include-hook-events --no-session-persistence --settings $LIB_DIR/seat-settings.json --mcp-config $LIB_DIR/seat-mcp.json --strict-mcp-config --setting-sources project,local" 2>&1 )"
# The limits only bind a program the account's own manager runs, so one is started that way, and its real control group and the slice's real limits are read.
SEAT_UID="$( as_seat 'id -u' )"
# The account's manager is started for this check, as the harness starts it before a run, and stopped again.
systemctl start "user@$SEAT_UID.service"
must "a seat program runs under the limited slice" "[[ \"\$( XDG_RUNTIME_DIR=/run/user/$SEAT_UID DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$SEAT_UID/bus systemd-run --user --scope --quiet cat /proc/self/cgroup )\" == */user-$SEAT_UID.slice/* ]]"
limits="$( systemctl show "user-$SEAT_UID.slice" -p TasksMax -p MemoryMax 2>&1 )"
systemctl stop "user@$SEAT_UID.service"
# systemctl show prints the properties in its own order, so each value is read by name; a missing, empty or infinite one fails.
if [[ "$limits" =~ TasksMax=([0-9]+) && "$limits" =~ MemoryMax=([0-9]+) ]]; then pass "the seat slice has a task and a memory limit"; else fail "the seat slice has a task and a memory limit"; fi
said() { case "$session" in *"$2"*) pass "$1" ;; *) fail "$1" ;; esac; }
# The result line must hold both: a session that is not signed in says success with is_error true, and a run that stopped early may say is_error false.
finished=$( grep -F '"subtype":"success"' <<< "$session" ) || true
if grep -qF '"is_error":false' <<< "$finished"; then pass "headless session answers"; else fail "headless session answers"; fi
said "session bills no API key" '"apiKeySource":"none"'
said "session runs the start hooks" '"hook_event":"SessionStart"'
said "session loads the Lupin MCP tools" '"name":"cosa-voice","status":"connected"'

exit $FAILED
