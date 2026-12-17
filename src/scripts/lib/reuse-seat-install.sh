#!/bin/bash
# Install the seat wrapper as root's own copy, and the one sudoers line that lets the harness run it. Run it as root
# on the test VM, after reuse-seat-account.sh, and again whenever the wrapper changes.
#   sudo bash src/scripts/lib/reuse-seat-install.sh <admin user>
# The line lets the admin user run that one program as the seat account and nothing else. The seat account can write
# neither the program nor the line, and gets no sudo of its own.
# It also sets up the key proxy a run's container calls in place of the model server. The proxy runs as its own account,
# which alone reads a copy of the model key, and listens on the run network's address. The seat account is cut off from
# it. It needs harness-provision to have run. Run it again after a reboot, which drops the firewall rule.
set -euo pipefail

die() { echo "$*" >&2; exit 3; }

SEAT_USER="lupin-seat"
ADMIN_USER="${1:-}"
EXPERIMENT_DIR="${LUPIN_VM_EXPERIMENT_DIR:-/mnt/lupin-data/reuse-experiment}"
LIB_DIR="${LUPIN_SEAT_LIB_DIR:-/usr/local/lib/reuse-seat}"
SUDOERS="${LUPIN_SEAT_SUDOERS:-/etc/sudoers.d/reuse-seat}"
SOURCE="$( dirname "${BASH_SOURCE[0]}" )/../../lupin_mcp/reuse_harness/seat_wrapper.py"
WRAPPER="$LIB_DIR/seat_wrapper.py"
PROXY_USER="lupin-proxy"
PROXY_SOURCE="$( dirname "${BASH_SOURCE[0]}" )/reuse_key_proxy.py"
PROXY="$LIB_DIR/reuse_key_proxy.py"
PROXY_DIR="${LUPIN_PROXY_DIR:-/etc/reuse-proxy}"
UNIT_NAME="reuse-key-proxy.service"
UNIT="${LUPIN_PROXY_UNIT:-/etc/systemd/system/$UNIT_NAME}"
VM_ROOT="${LUPIN_VM_ROOT:-/mnt/lupin-data/lupin}"
SETTINGS="$EXPERIMENT_DIR/proxy.env"

[[ "$ADMIN_USER" =~ ^[a-z_][a-z0-9_-]{0,63}$ ]] || die "give the admin user's account name, not '$ADMIN_USER'"
[ "$( id -u )" = 0 ] || die "run this as root"
[ "$ADMIN_USER" != "$SEAT_USER" ] && [ "$ADMIN_USER" != root ] || die "the line is for the admin user, not '$ADMIN_USER'"
id -u "$ADMIN_USER" >/dev/null 2>&1 || die "there is no account $ADMIN_USER"
id -u "$SEAT_USER" >/dev/null 2>&1 || die "there is no account $SEAT_USER: run reuse-seat-account.sh first"
[ -s "$SOURCE" ] || die "no wrapper at $SOURCE"
[ -s "$PROXY_SOURCE" ] || die "no key proxy at $PROXY_SOURCE"
[ -f "$SETTINGS" ] || die "no $SETTINGS: run harness-provision first"
value() { sed -n "s/^$1=\"\\(.*\\)\"\$/\\1/p" "$SETTINGS"; }
address="$( value LUPIN_PROXY_ADDRESS )"
port="$( value LUPIN_PROXY_PORT )"
upstream="$( value LUPIN_PROXY_UPSTREAM )"
key_name="$( value LUPIN_PROXY_KEY_NAME )"
# These go into a unit file and a firewall rule, so each is matched whole.
[[ "$address" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] && [ "$address" != 0.0.0.0 ] || die "not a run network address: '$address'"
[[ "$port" =~ ^[0-9]{4,5}$ ]] || die "not a port: '$port'"
[[ "$upstream" =~ ^https?://[A-Za-z0-9._:/-]+$ ]] || die "not a model server address: '$upstream'"
[[ "$key_name" =~ ^[A-Za-z0-9_-][A-Za-z0-9._-]*$ ]] || die "not a key name: '$key_name'"
key="$VM_ROOT/src/conf/keys/$key_name"
[ -s "$key" ] || die "no key at $key"

install -d -o root -g root -m 755 "$LIB_DIR"
install -o root -g root -m 755 "$SOURCE" "$WRAPPER"
# The harness's copies of fetched commits: the admin user writes them and the seat account only reads them.
install -d -o "$ADMIN_USER" -m 755 "$EXPERIMENT_DIR/test-trees"

# The line is checked before it is put in place, because a broken sudoers file takes sudo away.
line="$ADMIN_USER ALL=($SEAT_USER) NOPASSWD: /usr/bin/python3 -I $WRAPPER *"
new="$( mktemp )"
trap 'rm -f "$new"' EXIT
printf '%s\n' "$line" > "$new"
visudo -cf "$new" >/dev/null || die "the sudoers line does not parse: $line"
install -o root -g root -m 440 "$new" "$SUDOERS"
echo "SEAT_WRAPPER_INSTALLED $WRAPPER"

id -u "$PROXY_USER" >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$PROXY_USER"
install -o root -g root -m 755 "$PROXY_SOURCE" "$PROXY"
install -d -o root -g "$PROXY_USER" -m 750 "$PROXY_DIR"
install -o "$PROXY_USER" -g "$PROXY_USER" -m 400 "$key" "$PROXY_DIR/model-key"
printf '%s\n' "[Unit]" "Description=Adds the model key to a reuse experiment run's calls" "After=network-online.target docker.service" \
    "[Service]" "User=$PROXY_USER" "ExecStart=/usr/bin/python3 -I $PROXY $address $port $upstream $PROXY_DIR/model-key" \
    "Restart=on-failure" "RestartSec=5" "NoNewPrivileges=yes" "ProtectSystem=strict" "ProtectHome=yes" \
    "[Install]" "WantedBy=multi-user.target" > "$new"
install -o root -g root -m 644 "$new" "$UNIT"
systemctl daemon-reload
systemctl enable "$UNIT_NAME"
systemctl restart "$UNIT_NAME"
# Seats have no use for the proxy, so the seat account's own calls to it are dropped.
rule="-d $address -p tcp --dport $port -m owner --uid-owner $( id -u "$SEAT_USER" ) -j DROP"
iptables -C OUTPUT $rule 2>/dev/null || iptables -I OUTPUT $rule
echo "KEY_PROXY_INSTALLED $address:$port"
