#!/bin/bash
# Close the secret files that every account on the VM can read, and keep them readable to those who need them.
# reuse-seat-account.sh runs it, as root:  reuse-seat-close.sh <VM checkout> <admin home>
# It records owners and access lists first, so the change can be undone by hand:  setfacl --restore=<that file>
# Then it grants read by access list, takes all rights away from other accounts, and checks that the live server and
# a throwaway run container read every file they read before. If one cannot, it puts the old rights back.
set -euo pipefail

die() { echo "$*" >&2; exit 3; }

VM_ROOT="${1:-}"; ADMIN_HOME="${2:-}"
EXPERIMENT_DIR="${LUPIN_VM_EXPERIMENT_DIR:-/mnt/lupin-data/reuse-experiment}"
REST_CONTAINER="${LUPIN_VM_REST_CONTAINER:-lupin-rest-cloud-gpu}"
[ "$( id -u )" = 0 ] || die "run this as root"
[ -d "$VM_ROOT/src/conf/keys" ] || die "no $VM_ROOT/src/conf/keys"
[ -d "$ADMIN_HOME" ] || die "no admin home at $ADMIN_HOME"
command -v setfacl >/dev/null && command -v getfacl >/dev/null || die "no setfacl and getfacl: install the acl package"
[ -f "$EXPERIMENT_DIR/run-container.env" ] || die "no $EXPERIMENT_DIR/run-container.env: run harness-provision first"

value() { sed -n "s/^$1=\"\\(.*\\)\"\$/\\1/p" "$EXPERIMENT_DIR/run-container.env"; }
run_user="$( value LUPIN_REUSE_RUN_USER )"
run_image="$( value LUPIN_REUSE_RUN_IMAGE )"
[ -n "$run_user" ] && [ -n "$run_image" ] || die "run-container.env names no run user and image"
admin_uid="$( stat -c %u "$ADMIN_HOME" )"
app_uid="$( docker exec "$REST_CONTAINER" id -u )" || die "cannot ask $REST_CONTAINER for its uid"

files=()
for path in "$VM_ROOT"/src/conf/keys/* "$VM_ROOT/.env" "$VM_ROOT/cloud-gpu.env" "$VM_ROOT/cloud-test.env"; do
    [ -f "$path" ] && files+=( "$path" )
done

# The live server sees the checkout at /var/lupin. A run container sees only the files it is given.
server_reads() { docker exec "$REST_CONTAINER" test -r "/var/lupin${1#"$VM_ROOT"}"; }
run_reads() { docker run --rm --user "$run_user" -v "$1:/probe:ro" "$run_image" test -r /probe; }
mounted=" $( value LUPIN_REUSE_RUN_MOUNTS | tr ';' '\n' | sed 's/:.*//' | tr '\n' ' ' )"
server_before=(); run_before=()
for path in "${files[@]}"; do
    server_reads "$path" && server_before+=( "$path" )
done
# A run's container must read every file it is given now, or the check afterwards would skip that file.
for path in $mounted; do
    run_reads "$path" || die "a run container cannot read $path now, so the check afterwards would prove nothing"
    run_before+=( "$path" )
done
[ "${#server_before[@]}" -gt 0 ] && [ "${#run_before[@]}" -gt 0 ] || die "the server or a run container reads no key now, so the check afterwards would prove nothing"

record="$ADMIN_HOME/seat-rights-before-$( date -u +%Y%m%dT%H%M%SZ ).facl"
getfacl -p "$ADMIN_HOME" "$VM_ROOT/src/conf/keys" "${files[@]}" > "$record"
echo "RECORDED $record"
original="$ADMIN_HOME/seat-rights-original.facl"
[ -e "$original" ] || cp "$record" "$original"
echo "ORIGINAL_RIGHTS $original"
# Any way out before the check has passed puts the old rights back: an error, a dropped SSH session or Ctrl-C.
# The restore comes before the message, and a closed terminal must not stop either.
verified=""
restore() {
    [ -n "$verified" ] && return 0
    trap '' HUP INT TERM PIPE
    setfacl --restore="$record" && echo "RESTORED from $record" >&2
}
trap restore EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
trap '' PIPE

grant="u:$admin_uid:r,u:$app_uid:r,u:${run_user%%:*}:r"
setfacl -m "u:$admin_uid:rx,u:$app_uid:rx,u:${run_user%%:*}:rx" "$VM_ROOT/src/conf/keys"
setfacl -m "$grant" "${files[@]}"
chmod o-rwx "$VM_ROOT/src/conf/keys" "${files[@]}" "$ADMIN_HOME"

lost=""
for path in "${server_before[@]}"; do server_reads "$path" || lost="$lost the server cannot read $path;"; done
for path in "${run_before[@]}"; do run_reads "$path" || lost="$lost a run container cannot read $path;"; done
if [ -n "$lost" ]; then die "not closed:$lost"; fi
verified=1
echo "SECRET_FILES_CLOSED ${#files[@]}"
