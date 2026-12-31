#!/bin/bash
# Install reuse-harness-watcher, the service that starts and stops harness runs for the queue job. Run it as root on the
# test VM, between runs, and again whenever the watcher, the start function or the file formats change.
#   cd /mnt/lupin-data/reuse-experiment/lupin && sudo bash src/scripts/lib/reuse-harness-watcher-install.sh <login user> <model id>[,<model id>...]
# Run it from the experiment clone, never from the app checkout: the server container can write that one, and root
# must not run a script the container can change.
# The code is copied to a root-owned folder, because the checkout can be written from the server container and the login
# user has sudo. The service runs as the login user and may start only a run of one of the models named here.
# It makes the two folders shared with the server container: requests, which the container's group can write, and
# status, which only the login user can write. The container is given them by docker-compose.cloud-gpu.yml.
set -euo pipefail

die() { echo "$*" >&2; exit 3; }

LOGIN_USER="${1:-}"
MODELS="${2:-}"
SEAT_USER="lupin-seat"
EXPERIMENT_DIR="${LUPIN_VM_EXPERIMENT_DIR:-/mnt/lupin-data/reuse-experiment}"
BRIDGE_DIR="${LUPIN_VM_BRIDGE_DIR:-/mnt/lupin-data/projects-data/lupin/reuse-harness}"
HOLD_DIR="${LUPIN_VM_HOLD_DIR:-$EXPERIMENT_DIR/HOLD.d}"
STAMP="${LUPIN_VM_PIP_ROOT:-/mnt/lupin-data/planning-is-prompting}.source-ref"
SHEET_FREEZE="${LUPIN_VM_SHEET_FREEZE:-F1}"
STOP_SECONDS="${LUPIN_VM_STOP_SECONDS:-900}"
# The user id the server container runs as, which its group id equals.
CONTAINER_GID="${LUPIN_VM_CONTAINER_GID:-1001}"
LIB_DIR="${LUPIN_SEAT_LIB_DIR:-/usr/local/lib/reuse-seat}/watcher"
UNIT_NAME="reuse-harness-watcher.service"
UNIT="${LUPIN_WATCHER_UNIT:-/etc/systemd/user/$UNIT_NAME}"
SOURCE_DIR="$( dirname "${BASH_SOURCE[0]}" )/../.."
FILES=( cosa/utils/atomic_json.py cosa/utils/host_run_files.py lupin_mcp/reuse_harness/unit_start.py lupin_mcp/reuse_harness/host_watcher.py )

[[ "$LOGIN_USER" =~ ^[a-z_][a-z0-9_-]{0,63}$ ]] || die "give the login user's account name, not '$LOGIN_USER'"
[ "$( id -u )" = 0 ] || die "run this as root"
[ "$LOGIN_USER" != "$SEAT_USER" ] && [ "$LOGIN_USER" != root ] || die "the service is for the login user, not '$LOGIN_USER'"
login_uid="$( id -u "$LOGIN_USER" 2>/dev/null )" || die "there is no account $LOGIN_USER"
# One model id, then commas and more. A "]" stands first inside a bracket expression to stand for itself.
MODEL='[A-Za-z0-9][][A-Za-z0-9._:@-]*'
[[ "$MODELS" =~ ^$MODEL(,$MODEL)*$ ]] || die "give the model ids a run may use, separated by commas, not '$MODELS'"
[[ "$SHEET_FREEZE" =~ ^F[0-9]+$ ]] || die "not a freeze point name such as F1: '$SHEET_FREEZE'"
[[ "$STOP_SECONDS" =~ ^[1-9][0-9]{0,4}$ ]] || die "not a number of seconds: '$STOP_SECONDS'"
[[ "$CONTAINER_GID" =~ ^[0-9]{1,7}$ ]] || die "not a group id: '$CONTAINER_GID'"
[ -d "$EXPERIMENT_DIR/lupin" ] || die "no clone at $EXPERIMENT_DIR/lupin: run harness-setup first"
for file in "${FILES[@]}"; do [ -s "$SOURCE_DIR/$file" ] || die "no $SOURCE_DIR/$file"; done
# A link here would have root make or hand over a folder somewhere else.
for folder in "$BRIDGE_DIR" "$BRIDGE_DIR/requests" "$BRIDGE_DIR/status"; do [ ! -L "$folder" ] || die "$folder is a link"; done

# Each package folder gets an empty marker, so that nothing of the repository's own packages comes with the copy.
for package in cosa cosa/utils lupin_mcp lupin_mcp/reuse_harness; do
    install -d -o root -g root -m 755 "$LIB_DIR/$package"
    install -o root -g root -m 644 /dev/null "$LIB_DIR/$package/__init__.py"
done
for file in "${FILES[@]}"; do install -o root -g root -m 644 "$SOURCE_DIR/$file" "$LIB_DIR/$file"; done

new="$( mktemp )"
trap 'rm -f "$new"' EXIT
python3 -I -c 'import json, sys
experiment, bridge, hold, stamp, freeze, seconds, models = sys.argv[ 1: ]
print( json.dumps( { "experiment_dir" : experiment, "bridge_dir" : bridge, "hold_dir" : hold, "workflow_stamp" : stamp,
                     "sheet_freeze" : freeze, "stop_seconds" : int( seconds ), "models" : models.split( "," ) }, indent=4 ) )' \
    "$EXPERIMENT_DIR" "$BRIDGE_DIR" "$HOLD_DIR" "$STAMP" "$SHEET_FREEZE" "$STOP_SECONDS" "$MODELS" > "$new"
install -o root -g root -m 644 "$new" "$LIB_DIR/config.json"

install -d -o "$LOGIN_USER" -m 755 "$BRIDGE_DIR" "$BRIDGE_DIR/status"
install -d -o "$LOGIN_USER" -g "$CONTAINER_GID" -m 770 "$BRIDGE_DIR/requests"

# The working folder is the root-owned copy, so that is where python -m looks first. -s leaves out the user's own packages.
printf '%s\n' "[Unit]" "Description=Starts and stops reuse experiment runs for the queue job" "ConditionUser=$LOGIN_USER" \
    "[Service]" "WorkingDirectory=$LIB_DIR" "UnsetEnvironment=PYTHONPATH" "UMask=0022" \
    "ExecStart=/usr/bin/python3 -s -B -m lupin_mcp.reuse_harness.host_watcher --config $LIB_DIR/config.json" \
    "Restart=always" "RestartSec=5" \
    "[Install]" "WantedBy=default.target" > "$new"
install -o root -g root -m 644 "$new" "$UNIT"

# Lingering starts the user's manager at boot, and keeps it and the runs after the login ends.
loginctl enable-linger "$LOGIN_USER"
as_user() { runuser -u "$LOGIN_USER" -- env "XDG_RUNTIME_DIR=/run/user/$login_uid" systemctl --user "$@"; }
as_user daemon-reload
as_user enable "$UNIT_NAME"
as_user restart "$UNIT_NAME"
echo "WATCHER_INSTALLED $LIB_DIR models=$MODELS"
