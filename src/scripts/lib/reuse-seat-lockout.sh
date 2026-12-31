#!/bin/bash
# Close to the seat account what a run must not read. Run it as root on the test VM; reuse-seat-install.sh runs it too.
#   sudo bash src/scripts/lib/reuse-seat-lockout.sh
# It works from what the account needs, and closes everything else: every entry of the experiment folder but the ones in
# the first list below, and every entry of the harness's checkout but its .venv, src and node_modules/typescript. In src it closes the web client and
# the tests, and every picture, and outside that folder the pushed git bundle. It moves earlier runs and the old full
# checkout out of the seat's home, to a folder only root can enter. It deletes nothing. Run it again before each build:
# files made after a run are readable until then. It refuses while a build runs. The wrapper's "locked" verb has the last word, at every run's start.
set -euo pipefail

die() { echo "$*" >&2; exit 3; }

SEAT_USER="${LUPIN_SEAT_USER:-lupin-seat}"
EXPERIMENT_DIR="${LUPIN_VM_EXPERIMENT_DIR:-/mnt/lupin-data/reuse-experiment}"
CHECKOUT="$EXPERIMENT_DIR/lupin"
KEPT="${LUPIN_SEAT_KEPT_DIR:-/var/lib/lupin-kept}"
BUNDLE="${LUPIN_VM_BUNDLE:-/mnt/lupin-data/lupin-wip.bundle}"
SHARED="${LUPIN_SEAT_SHARED_DATA:-/mnt/lupin-data/projects-data}"
LIVE="${LUPIN_VM_ROOT:-/mnt/lupin-data/lupin}"

[ "$( id -u )" = 0 ] || die "run this as root"
SEAT_HOME="$( getent passwd "$SEAT_USER" | cut -d: -f6 )"
[ -n "$SEAT_HOME" ] && [ -d "$SEAT_HOME" ] || die "no home of $SEAT_USER"
[ -d "$CHECKOUT/src" ] || die "no checkout at $CHECKOUT"
. "$( dirname "${BASH_SOURCE[0]}" )/reuse-seat-idle.sh"
refuse_while_running "$SEAT_USER"

# Made now if missing, so that what the harness writes there later is already behind a closed folder.
for folder in "$EXPERIMENT_DIR/runs" "$EXPERIMENT_DIR/status" "$EXPERIMENT_DIR/token-watch"; do
    [ -d "$folder" ] || install -d -o "$( stat -c %U "$CHECKOUT" )" -m 750 "$folder"
done

# Taking the others' bits off stops the seat account from reading or entering; the owner keeps access. The two lists match
# SEAT_MAY_ENTER and IN_CHECKOUT in seat_wrapper.py, and a test holds them equal.
SEAT_MAY_ENTER="lupin browsers uv-python uv-cache profiles test-trees"
IN_CHECKOUT=".venv src node_modules"
close() { if [ -e "$1" ] && [ ! -L "$1" ]; then chmod o-rwx "$1"; fi; }
close_all_but() {    # <folder> <names that stay open>
    local path
    for path in "$1"/* "$1"/.[!.]*; do
        case " $2 " in *" ${path##*/} "*) ;; *) close "$path" ;; esac
    done
}
close_all_but "$EXPERIMENT_DIR" "$SEAT_MAY_ENTER"
close_all_but "$CHECKOUT" "$IN_CHECKOUT"
# The reuse server reads the TypeScript compiler here, and nothing else in it: jscpd, a duplicate detector, would spoil a
# build's count. The folder is opened again, because an earlier lockout closed it, and every other entry is closed.
IN_PACKAGES="typescript"
PACKAGES="$CHECKOUT/node_modules"
if [ -d "$PACKAGES" ] && [ ! -L "$PACKAGES" ]; then
    chmod o+rx "$PACKAGES"
    close_all_but "$PACKAGES" "$IN_PACKAGES"
fi
for path in "$CHECKOUT/src/lupin_app/static" "$CHECKOUT/src/tests" "$BUNDLE" "$EXPERIMENT_DIR"/test-trees/*; do
    close "$path"
done
find "$CHECKOUT" \( -name .venv -o -name node_modules \) -prune -o -type f \
    \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.gif' -o -iname '*.webp' -o -iname '*.mp4' \) -exec chmod o-rwx {} +

# -n leaves a folder's mask as it is: recalculating a narrowed mask would widen what other accounts may do there.
# Other repos' servers write lookup records in the shared projects-data folder, so it stays where it is and open to
# them; an access list entry closes it to the seat account alone. Undo: setfacl -x u:lupin-seat <folder>.
if [ -d "$SHARED" ]; then setfacl -n -m "u:$SEAT_USER:---" "$SHARED"; fi

# The live checkout holds the original web client and jscpd, and the live server and other accounts work in it, so it
# gets the same entry, for the seat account alone. Undo: setfacl -x u:lupin-seat /mnt/lupin-data/lupin
if [ -d "$LIVE" ]; then setfacl -n -m "u:$SEAT_USER:---" "$LIVE"; fi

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
