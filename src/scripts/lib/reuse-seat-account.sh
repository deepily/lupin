#!/bin/bash
# Make the separate account the reuse experiment's seats run as. Run it once, as root, on the test VM, and again
# after a reboot, which drops the firewall rule. It may be run again at any time.
#   sudo bash src/scripts/lib/reuse-seat-account.sh <admin home>
# It needs harness-provision to have run, and it changes rights on the live checkout: run it only when that is agreed.
# It installs Claude Code for the account. Signing it in is left to a person.
# The account gets no sudo and no docker. It cannot reach the metadata server, which hands out the VM account's
# token. Name lookups stay, because the same address answers them. reuse-seat-rights.sh then proves the rights.
set -euo pipefail

die() { echo "$*" >&2; exit 3; }

SEAT_USER="${LUPIN_SEAT_USER:-lupin-seat}"
ADMIN_HOME="${1:-}"
VM_ROOT="${LUPIN_VM_ROOT:-/mnt/lupin-data/lupin}"
# The account's number, named here. Left to useradd it was 1001 on the test VM, which owns the live checkout and its
# secret files and runs the servers' containers, so the account would have owned what it must not read.
SEAT_UID="${LUPIN_SEAT_UID:-2001}"
[[ "$SEAT_USER" =~ ^[a-z][a-z0-9-]{0,30}$ ]] || die "LUPIN_SEAT_USER is not an account name: '$SEAT_USER'"
[ "$( id -u )" = 0 ] || die "run this as root"
[ -d "$ADMIN_HOME" ] || die "give the admin home folder, which the account must not read"
[[ "$SEAT_UID" =~ ^[1-9][0-9]{3,4}$ ]] || die "LUPIN_SEAT_UID is not an account number: '$SEAT_UID'"

# The number must own no part of the live checkout and run none of its servers. It is checked before an account is made
# with it, and an account made earlier is checked too.
live_paths=( "$VM_ROOT" "$VM_ROOT/src" "$VM_ROOT/src/conf/keys" "$ADMIN_HOME" )
container="${LUPIN_VM_REST_CONTAINER:-lupin-rest-cloud-gpu}"
seat_uid="$( id -u "$SEAT_USER" 2>/dev/null )" || seat_uid="$SEAT_UID"
owners=" $( stat -c %u "${live_paths[@]}" | tr '\n' ' ' )" || die "cannot read who owns $VM_ROOT"
case "$owners" in *" $seat_uid "*) die "$SEAT_USER has the number $seat_uid, which owns the live checkout or the admin home: give it another with usermod --uid" ;; esac
server_uid="$( docker exec "$container" id -u )" || die "cannot ask the live server for its uid"
[ "$server_uid" != "$seat_uid" ] || die "$SEAT_USER has the number $seat_uid, which the live server runs as: give it another with usermod --uid"
live_gids=" $( stat -c %g "${live_paths[@]}" | tr '\n' ' ' )" || die "cannot read which groups own $VM_ROOT"
server_gids="$( docker exec "$container" id -G )" || die "cannot ask the live server for its groups"
id -u "$SEAT_USER" >/dev/null 2>&1 || useradd --uid "$SEAT_UID" --user-group --create-home --shell /bin/bash "$SEAT_USER"
# usermod --uid leaves the account's group as it was, so every group number is checked as well.
seat_gids="$( id -G "$SEAT_USER" )" || die "cannot read the groups of $SEAT_USER"
for gid in $seat_gids; do
    case "$live_gids $server_gids " in *" $gid "*) die "$SEAT_USER is in the group number $gid, which the live checkout, the admin home or the live server uses: take it out of that group, or give its own group another number" ;; esac
done
groups=" $( id -nG "$SEAT_USER" ) "
for group in sudo google-sudoers docker adm; do
    case "$groups" in *" $group "*) die "$SEAT_USER is in the group $group: take it out first" ;; esac
done

# Nothing the account leaves behind may start a process later: no crontab, no at job and no lingering session.
# An allow file overrides a deny file, so an account named in one is refused. With neither at file only root may use
# at, and making a deny file would open it to everyone else.
ETC="${LUPIN_ETC_DIR:-/etc}"
for kind in cron at; do
    ! grep -qx "$SEAT_USER" "$ETC/$kind.allow" 2>/dev/null || die "$SEAT_USER is named in $ETC/$kind.allow: take it out first"
    [ "$kind" = at ] && [ ! -e "$ETC/at.deny" ] && continue
    if ! grep -qx "$SEAT_USER" "$ETC/$kind.deny" 2>/dev/null; then
        # A last line with no newline would take the name onto its end, and the account would not be denied.
        [ ! -s "$ETC/$kind.deny" ] || [ -z "$( tail -c 1 "$ETC/$kind.deny" )" ] || echo >> "$ETC/$kind.deny"
        echo "$SEAT_USER" >> "$ETC/$kind.deny"
    fi
done
crontab -r -u "$SEAT_USER" 2>/dev/null || true
loginctl disable-linger "$SEAT_USER" || die "lingering could not be turned off for $SEAT_USER"

rule="-d 169.254.169.254 -p tcp ! --dport 53 -m owner --uid-owner $( id -u "$SEAT_USER" ) -j DROP"
iptables -C OUTPUT $rule 2>/dev/null || iptables -I OUTPUT $rule
# The admin home and the checkout's secret files are closed to other accounts, with a record to undo it by.
bash "$( dirname "${BASH_SOURCE[0]}" )/reuse-seat-close.sh" "$VM_ROOT" "$ADMIN_HOME"

# The same install as lupin-vm.sh install-cli: the claude that the Agent SDK ships, linked onto the PATH.
as_seat() { runuser -l "$SEAT_USER" -c "$1"; }
as_seat 'test -x "$HOME/.local/bin/claude"' || as_seat 'set -eo pipefail
curl -LsSf https://astral.sh/uv/install.sh | sh
uv="$HOME/.local/bin/uv"
"$uv" python install 3.13
"$uv" venv --clear --python 3.13 "$HOME/.venvs/claude-agent-sdk"
"$uv" pip install --python "$HOME/.venvs/claude-agent-sdk/bin/python" -q claude-agent-sdk
claude="$( "$HOME/.venvs/claude-agent-sdk/bin/python" -c "import claude_agent_sdk as m, pathlib as p; print(p.Path(m.__file__).parent / \"_bundled\" / \"claude\")" )"
mkdir -p "$HOME/.local/bin"
ln -sf "$claude" "$HOME/.local/bin/claude"
test -x "$HOME/.local/bin/claude"' || die "Claude Code could not be installed for $SEAT_USER"
echo "SEAT_ACCOUNT_READY $SEAT_USER"
