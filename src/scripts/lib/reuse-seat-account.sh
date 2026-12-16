#!/bin/bash
# Make the separate account the reuse experiment's seats run as. Run it once, as root, on the test VM, and again
# after a reboot, which drops the firewall rule. It may be run again at any time.
#   sudo bash src/scripts/lib/reuse-seat-account.sh <admin home>
# The account gets no sudo and no docker. It cannot reach the metadata server, which hands out the VM account's
# token. Name lookups stay, because the same address answers them. reuse-seat-rights.sh then proves the rights.
set -euo pipefail

die() { echo "$*" >&2; exit 3; }

SEAT_USER="${LUPIN_SEAT_USER:-lupin-seat}"
ADMIN_HOME="${1:-}"
[[ "$SEAT_USER" =~ ^[a-z][a-z0-9-]{0,30}$ ]] || die "LUPIN_SEAT_USER is not an account name: '$SEAT_USER'"
[ "$( id -u )" = 0 ] || die "run this as root"
[ -d "$ADMIN_HOME" ] || die "give the admin home folder, which the account must not read"

id -u "$SEAT_USER" >/dev/null 2>&1 || useradd --create-home --shell /bin/bash "$SEAT_USER"
groups=" $( id -nG "$SEAT_USER" ) "
for group in sudo google-sudoers docker adm; do
    case "$groups" in *" $group "*) die "$SEAT_USER is in the group $group: take it out first" ;; esac
done

rule="-d 169.254.169.254 -p tcp ! --dport 53 -m owner --uid-owner $( id -u "$SEAT_USER" ) -j DROP"
iptables -C OUTPUT $rule 2>/dev/null || iptables -I OUTPUT $rule
chmod o-rwx "$ADMIN_HOME"
echo "SEAT_ACCOUNT_READY $SEAT_USER"
