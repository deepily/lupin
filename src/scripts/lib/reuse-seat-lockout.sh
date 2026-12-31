#!/bin/bash
# Close to the seat account what a run must not read. Run it as root on the test VM; reuse-seat-install.sh runs it too.
#   sudo bash src/scripts/lib/reuse-seat-lockout.sh
# In the harness's checkout it closes the web client, the tests, io, the git history and every picture; the folder the
# reuse server runs from stays open. It closes the harness's worktrees, data folder and test trees, and the pushed git bundle.
# Run it again before each build: a finished run leaves trees the seat account can read.
# It moves earlier runs and the old full checkout out of the seat's home, to a folder only root can enter. It deletes
# nothing. The wrapper's "locked" verb then has the last word, at the start of every run.
set -euo pipefail

die() { echo "$*" >&2; exit 3; }

SEAT_USER="${LUPIN_SEAT_USER:-lupin-seat}"
EXPERIMENT_DIR="${LUPIN_VM_EXPERIMENT_DIR:-/mnt/lupin-data/reuse-experiment}"
CHECKOUT="$EXPERIMENT_DIR/lupin"
KEPT="${LUPIN_SEAT_KEPT_DIR:-/var/lib/lupin-kept}"
BUNDLE="${LUPIN_VM_BUNDLE:-/mnt/lupin-data/lupin-wip.bundle}"

[ "$( id -u )" = 0 ] || die "run this as root"
SEAT_HOME="$( getent passwd "$SEAT_USER" | cut -d: -f6 )"
[ -n "$SEAT_HOME" ] && [ -d "$SEAT_HOME" ] || die "no home of $SEAT_USER"
[ -d "$CHECKOUT/src" ] || die "no checkout at $CHECKOUT"

# Made now if missing, so that what the harness writes there later is already behind a closed folder.
for folder in "$CHECKOUT/.claude/worktrees" "$EXPERIMENT_DIR/runs"; do
    [ -d "$folder" ] || install -d -o "$( stat -c %U "$CHECKOUT" )" -m 750 "$folder"
done

# Taking the others' bits off a folder stops the seat account from entering it; the admin user owns it and keeps access.
for path in "$CHECKOUT/.git" "$CHECKOUT/src/lupin_app/static" "$CHECKOUT/src/tests" "$CHECKOUT/io" "$CHECKOUT/.claude/worktrees" "$EXPERIMENT_DIR/runs" "$BUNDLE" "$EXPERIMENT_DIR"/test-trees/*; do
    [ -e "$path" ] && [ ! -L "$path" ] || continue
    chmod o-rwx "$path"
done
find "$CHECKOUT" \( -name .venv -o -name node_modules \) -prune -o -type f \
    \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.gif' -o -iname '*.webp' -o -iname '*.mp4' \) -exec chmod o-rwx {} +

# The seat owns its runs, so a mode would not hold: they leave its home. A move across disks would copy and delete.
[ ! -L "$SEAT_HOME/runs" ] || die "$SEAT_HOME/runs is a link"
moving=()
[ ! -e "$SEAT_HOME/rights-clone" ] || moving+=( "$SEAT_HOME/rights-clone" )
for run in "$SEAT_HOME"/runs/*; do [ ! -e "$run" ] || moving+=( "$run" ); done
if [ "${#moving[@]}" -gt 0 ]; then
    [ -d "$KEPT" ] || install -d -m 700 "$KEPT"
    [ "$( stat -c %d "$KEPT" )" = "$( stat -c %d "$SEAT_HOME" )" ] || die "$KEPT is on another disk than $SEAT_HOME"
    into="$( mktemp -d "$KEPT/$( date +%Y%m%dT%H%M%S ).XXXXXX" )"
    for path in "${moving[@]}"; do mv -n -T "$path" "$into/$( basename "$path" )"; done
    echo "SEAT_MOVED ${#moving[@]} $into"
fi
echo "SEAT_LOCKED_OUT $CHECKOUT"
