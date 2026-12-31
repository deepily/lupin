# The harness-run, harness-cleanup, harness-setup and harness-provision verbs of lupin-vm.sh, which sources this file. It is not run on its own.
# It uses lupin-vm.sh's log, die, require_project, refuse_while_held, do_push_bundle, remote_script, VM_ names
# and TEST_SECRETS_DIR.

# Where the clone, the run folders and the files harness-run names are on the VM.
VM_EXPERIMENT_DIR="${LUPIN_VM_EXPERIMENT_DIR:-/mnt/lupin-data/reuse-experiment}"
# The answer sheet freeze point harness-run names, the same for both arms of a pair.
VM_SHEET_FREEZE="${LUPIN_VM_SHEET_FREEZE:-F1}"
# Seconds a stopped run gets for its own cleanup before it is killed. The cleanup after it gets as long again.
VM_STOP_SECONDS="${LUPIN_VM_STOP_SECONDS:-900}"
# How each run is doing, as <run id>.json, and how it ended, as <run id>.end.json.
VM_STATUS_DIR="$VM_EXPERIMENT_DIR/status"

# Read the run id from $1 into HR_ID, and set what harness-run and harness-cleanup share. $2 = the verb.
# The id's pattern is the seat wrapper's, which would refuse a wider one only after the run's server is up.
harness_run_words() {
    HR_ID="$1"
    [[ "$HR_ID" =~ ^[a-z0-9][a-z0-9-]{0,39}$ ]] || die "$2 needs a run id of 1 to 40 lowercase letters, digits or '-' first, got '$HR_ID'"
    [[ "$VM_STOP_SECONDS" =~ ^[1-9][0-9]{0,4}$ ]] || die "LUPIN_VM_STOP_SECONDS is not a number of seconds: '$VM_STOP_SECONDS'"
    HR_CLONE="$VM_EXPERIMENT_DIR/lupin"
    HR_UNIT="--property=EnvironmentFile=$VM_EXPERIMENT_DIR/variables.env --property=EnvironmentFile=$VM_EXPERIMENT_DIR/run-container.env --working-directory=$HR_CLONE --setenv=LUPIN_ROOT=$HR_CLONE --setenv=PYTHONPATH=$HR_CLONE/src"
    HR_CLEANUP="$HR_CLONE/.venv/bin/python -m lupin_mcp.reuse_harness.cleanup --run-id $HR_ID --hold-dir $VM_HOLD_DIR --status-dir $VM_STATUS_DIR"
}

# Gigabytes that must be free before anything is built or run. The venv alone is about 7 GB, and the database and
# the runs grow beside it. The system root gets only Chromium's libraries, and it holds the live server.
VM_EXPERIMENT_NEED_GB=20
VM_ROOT_NEED_GB=2
# The remote lines that refuse, naming the free and the needed figure.
VM_SPACE_CHECK="for want in $VM_EXPERIMENT_DIR:$VM_EXPERIMENT_NEED_GB /:$VM_ROOT_NEED_GB; do
    at=\${want%:*} need=\${want##*:}
    [ -d \$at ] || { echo \"no \$at: run harness-setup first\" >&2; exit 3; }
    free=\$( df -Pk \$at | awk 'NR == 2 { print int( \$4 / 1048576 ) }' )
    [ \"\${free:-0}\" -ge \$need ] || { echo \"not enough free space on the disk of \$at: \${free:-unknown} GB free, \$need GB needed\" >&2; exit 3; }
done"

case "$SUBCMD" in
    harness-run)
        # Start one run of the reuse experiment on the VM, as a detached user unit, so a dropped SSH session stops
        # nothing. The roots, the hold folder, the workflow stamp and the sheet config are added here, after the
        # caller's arguments, so the driver takes these values and a run cannot be started without them.
        #   harness-run <run-id> --arm <arm> --model-id <id> --frozen-sha <sha> (--pilot | --cap-working-days N) --start-reds <file>
        [[ "$VM_SHEET_FREEZE" =~ ^F[0-9]+$ ]] || die "LUPIN_VM_SHEET_FREEZE is not a freeze point name such as F1: '$VM_SHEET_FREEZE'"
        # `systemctl --user stop reuse-run-<run-id>` on the VM stops it. SIGINT goes to the harness alone, so the programs
        # its cleanup is using stay alive. Whatever ended the run, the cleanup step then removes what is left.
        harness_run_words "${1:-}" harness-run
        shift
        HR_ARGS=""
        [ "$#" -gt 0 ] && HR_ARGS="$( printf '%q ' "$@" )"
        # The disks are looked at again here: a run can follow provisioning by days.
        remote_script "harness-run $HR_ID" "$VM_SPACE_CHECK
# All runs share one seat account, and a second run's cleanup would stop the first one's seats.
if [ -e $VM_HOLD_DIR ]; then
    held=\$( find $VM_HOLD_DIR -mindepth 1 ) || { echo 'could not look for hold files in $VM_HOLD_DIR' >&2; exit 3; }
    [ -z \"\$held\" ] || { echo \"a run holds the VM, so nothing was started: \$held\" >&2; exit 3; }
fi
mkdir -p $VM_STATUS_DIR || exit 3
export XDG_RUNTIME_DIR=/run/user/\$(id -u)
systemd-run --user --collect --unit=reuse-run-$HR_ID $HR_UNIT --property=KillSignal=SIGINT --property=KillMode=mixed --property=TimeoutStopSec=$VM_STOP_SECONDS '--property=ExecStopPost=$HR_CLEANUP' $HR_CLONE/.venv/bin/python -m lupin_mcp.reuse_harness $HR_ARGS--run-id $HR_ID --repo-root $HR_CLONE --data-root $VM_EXPERIMENT_DIR/runs --hold-dir $VM_HOLD_DIR --keep-hold-on-failure --status-dir $VM_STATUS_DIR --workflow-stamp $VM_PIP_ROOT.source-ref --sheet-config $VM_EXPERIMENT_DIR/sheet-config.json --sheet-freeze $VM_SHEET_FREEZE --require-metadata-blocked"
        ;;

    harness-cleanup)
        # Remove what a run left when its own cleanup step could not, such as after a reboot of the VM. It refuses
        # while the run is alive, and does nothing for a run that left no hold file.
        #   harness-cleanup <run-id>
        [ $# -eq 1 ] || die "harness-cleanup needs:  lupin-vm.sh harness-cleanup <run-id>"
        harness_run_words "$1" harness-cleanup
        remote_script "harness-cleanup $HR_ID" "export XDG_RUNTIME_DIR=/run/user/\$(id -u)
systemd-run --user --wait --pipe --collect --unit=reuse-cleanup-$HR_ID $HR_UNIT --property=RuntimeMaxSec=$VM_STOP_SECONDS $HR_CLEANUP"
        ;;

    harness-setup)
        # Put what a run needs on the VM: the experiment clone at one commit, the sheet files, sheet-config.json
        # and the owner-only variables.env. It builds no venv and no database. It moves the clone, so it refuses
        # while a run holds the VM. The experiment database has passwords of its own and the runs a signing
        # secret of their own, made on the VM and left there; no login of this host or of the VM's other servers is read or sent. Secrets sent travel on stdin.
        #   harness-setup <branch>
        HS_BRANCH="${1:-}"
        [[ "$HS_BRANCH" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ && $# -eq 1 ]] \
            || die "harness-setup needs:  lupin-vm.sh harness-setup <branch>"
        [[ "$VM_SHEET_FREEZE" =~ ^F[0-9]+$ ]] || die "LUPIN_VM_SHEET_FREEZE is not a freeze point name such as F1: '$VM_SHEET_FREEZE'"
        require_project
        refuse_while_held harness-setup
        HS_CLONE="$VM_EXPERIMENT_DIR/lupin"
        HS_SHEET="$VM_EXPERIMENT_DIR/answer-sheet"
        HS_SOURCE="${LUPIN_VM_SHEET_SOURCE:-$( git -C "$( dirname "${BASH_SOURCE[0]}" )" rev-parse --show-toplevel )/io/answer-sheet/sheet}"
        HS_BLOCK="${LUPIN_MCP_CONFIG_BLOCK:-Lupin:+Development}"
        HS_VARS=""
        # One variables.env line. systemd reads the value inside double quotes, so a quote, backslash or newline is refused.
        hs_line() {
            case "$2" in *\"*|*\\*|*$'\n'*) die "harness-setup: $1 holds a quote, a backslash or a newline, which variables.env cannot carry" ;; esac
            HS_VARS="$HS_VARS$1=\"$2\""$'\n'
        }
        if [ "$DRY_RUN" -eq 0 ]; then
            # Everything is checked here, before anything is sent.
            for hs_name in LUPIN_REUSE_JEV_PACK_SIZE LUPIN_REUSE_JEV_TOKEN_CEILING; do
                [ -n "${!hs_name:-}" ] || die "harness-setup: set $hs_name first; nothing was sent"
            done
            for hs_name in freezes.jsonl qualification.jsonl boundary.json; do
                [ -f "$HS_SOURCE/$hs_name" ] || die "harness-setup: no $HS_SOURCE/$hs_name; nothing was sent"
            done
            python3 -I -c 'import json, sys; sys.exit( 0 if any( json.loads( line ).get( "name" ) == sys.argv[ 2 ] for line in open( sys.argv[ 1 ] ) if line.strip() ) else 1 )' \
                "$HS_SOURCE/freezes.jsonl" "$VM_SHEET_FREEZE" || die "harness-setup: no freeze point $VM_SHEET_FREEZE in $HS_SOURCE/freezes.jsonl; nothing was sent"
            hs_line LUPIN_ROOT "$HS_CLONE"
            # The VM's root disk is small and holds the live server; these downloads go to the data disk.
            hs_line UV_CACHE_DIR "$VM_EXPERIMENT_DIR/uv-cache"
            hs_line UV_PYTHON_INSTALL_DIR "$VM_EXPERIMENT_DIR/uv-python"
            hs_line PLAYWRIGHT_BROWSERS_PATH "$VM_EXPERIMENT_DIR/browsers"
            hs_line PYTHONPATH "$HS_CLONE/src"
            hs_line PLANNING_IS_PROMPTING_ROOT "$VM_PIP_ROOT"
            hs_line DEEPILY_PROJECTS_DIR "$VM_DEEPILY_PROJECTS_DIR"
            hs_line DEEPILY_DATA_DIR "$VM_DEEPILY_DATA_DIR"
            hs_line LUPIN_MCP_CONFIG_BLOCK "$HS_BLOCK"
            hs_line LUPIN_CONFIG_MGR_CLI_ARGS "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini config_block_id=$HS_BLOCK"
            hs_line LUPIN_REUSE_JEV_PACK_SIZE "$LUPIN_REUSE_JEV_PACK_SIZE"
            hs_line LUPIN_REUSE_JEV_TOKEN_CEILING "$LUPIN_REUSE_JEV_TOKEN_CEILING"
            # The role init-db-roles.sql makes. Its password is added on the VM, from the file made there.
            hs_line LUPIN_TEST_DB_USER lupin_test
            hs_line DB_HOST localhost
            hs_line DB_PORT "${LUPIN_VM_EXPERIMENT_DB_PORT:-5433}"
            # Verdicts and freeze points are added on the VM too. A file there is replaced only by one that starts
            # with all of it; anything else would lose what the VM added. All three are checked before anything is sent.
            for hs_name in freezes.jsonl qualification.jsonl sheet.jsonl; do
                [ -f "$HS_SOURCE/$hs_name" ] || continue
                remote_script "harness-setup check $hs_name" "f=$HS_SHEET/$hs_name; [ ! -f \$f ] || cmp -s -n \$(stat -c %s \$f) \$f -" < "$HS_SOURCE/$hs_name" \
                    || die "harness-setup: $HS_SHEET/$hs_name on the VM holds what $HS_SOURCE/$hs_name does not, or could not be read; bring the VM's file here first. Nothing was sent"
            done
        fi
        do_push_bundle "$HS_BRANCH" ""
        remote_script "harness-setup clone" "set -e
sudo install -d -o \$(id -u) -g \$(id -g) $VM_EXPERIMENT_DIR $VM_EXPERIMENT_DIR/runs $HS_SHEET
[ -d $HS_CLONE/.git ] || git init -q $HS_CLONE
git -C $HS_CLONE fetch -q /mnt/lupin-data/lupin-wip.bundle $HS_BRANCH
git -C $HS_CLONE checkout -q --detach $BUNDLED_SHA
printf '%s\n' '{\"folder\": \"$HS_SHEET\", \"learning\": true}' > $VM_EXPERIMENT_DIR/sheet-config.json
mkdir -p $VM_EXPERIMENT_DIR/secrets && chmod 700 $VM_EXPERIMENT_DIR/secrets
for n in db_admin_password db_app_password db_host_password db_test_password jwt_secret; do
    f=$VM_EXPERIMENT_DIR/secrets/\$n
    [ -s \$f ] || ( umask 077; python3 -I -c 'import secrets; print( secrets.token_hex( 32 ) )' > \$f )
done
echo CLONE_AT \$( git -C $HS_CLONE rev-parse HEAD )"
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would send freezes.jsonl, qualification.jsonl, boundary.json and sheet.jsonl if there is one, from $HS_SOURCE to $HS_SHEET, then variables.env (mode 600) on stdin to $VM_EXPERIMENT_DIR"
        else
            # A freeze point over no entries has no sheet.jsonl. One already on the VM is left, since verdicts are added there.
            for hs_name in freezes.jsonl qualification.jsonl boundary.json sheet.jsonl; do
                [ -f "$HS_SOURCE/$hs_name" ] || continue
                remote_script "harness-setup $hs_name" "cat > $HS_SHEET/$hs_name" < "$HS_SOURCE/$hs_name"
            done
            printf '%s' "$HS_VARS" | remote_script "harness-setup variables.env" "umask 077; pw=\$( cat $VM_EXPERIMENT_DIR/secrets/db_test_password ) && jwt=\$( cat $VM_EXPERIMENT_DIR/secrets/jwt_secret ) && [ -n \"\$pw\" ] && [ -n \"\$jwt\" ] && { cat; printf '%s=\"%s\"\\n' LUPIN_TEST_DB_PASSWORD \"\$pw\" JWT_SECRET_KEY \"\$jwt\"; } > $VM_EXPERIMENT_DIR/variables.env.new && mv -f $VM_EXPERIMENT_DIR/variables.env.new $VM_EXPERIMENT_DIR/variables.env"
            unset HS_VARS
        fi
        ;;

    harness-provision)
        # Build what the clone needs to run: its .venv with a Chromium, and a database server of its own. It runs after
        # harness-setup, which makes the clone, variables.env and the database password files, and after install-cli.
        # Every step is one remote command that holds no secret, so --dry-run prints them all. It may be run again.
        #   harness-provision
        [ $# -eq 0 ] || die "harness-provision takes no argument, got '$*'"
        HP_MEMORY="${LUPIN_VM_RUN_MEMORY:-12g}"
        HP_BLOCK="${LUPIN_VM_RUN_CONFIG_BLOCK:-Lupin:+Testing}"
        [[ "$HP_MEMORY" =~ ^[0-9]+[bkmg]$ ]] || die "LUPIN_VM_RUN_MEMORY is not a docker memory limit such as 12g: '$HP_MEMORY'"
        [[ "$HP_BLOCK" =~ ^[A-Za-z0-9:+._-]+$ ]] || die "LUPIN_VM_RUN_CONFIG_BLOCK is not a settings block name: '$HP_BLOCK'"
        require_project
        : "${LUPIN_GCP_PROJECT_ID:?LUPIN_GCP_PROJECT_ID is not set}"
        refuse_while_held harness-provision
        HP_CLONE="$VM_EXPERIMENT_DIR/lupin"
        HP_PORT="${LUPIN_VM_EXPERIMENT_DB_PORT:-5433}"
        HP_DB="lupin-pgvector-exp"
        HP_SECRETS="$VM_EXPERIMENT_DIR/secrets"
        HP_NETWORK="lupin-exp-network"
        HP_COMPOSE="docker-compose.vm-experiment-overlay.yml"
        # The model server and Google project settings are the app server's own. Only these names are read from it.
        HP_REQUIRED="LUPIN_MODEL_SERVER_URL LUPIN_MODEL_SERVER_API_KEY_NAME"
        HP_OPTIONAL="LUPIN_GCP_PROJECT_ID CLAUDE_CODE_USE_VERTEX CLOUD_ML_REGION ANTHROPIC_VERTEX_PROJECT_ID ANTHROPIC_DEFAULT_OPUS_MODEL ANTHROPIC_DEFAULT_SONNET_MODEL ANTHROPIC_DEFAULT_HAIKU_MODEL"
        HP_READ_REST="rest_env=\$( sudo docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' $REST_CONTAINER ) || { echo 'no $REST_CONTAINER container to read the settings from: deploy the VM first' >&2; exit 3; }
rest_value() { printf '%s\\n' \"\$rest_env\" | sed -n \"s/^\$1=//p\" | head -1; }"
        # A run is given no key of the live server. It mounts a placeholder under the model key's name, and calls the key
        # proxy that reuse-seat-install.sh puts on the run network's own address.
        [ -z "${LUPIN_VM_RUN_KEYS:-}" ] || die "LUPIN_VM_RUN_KEYS is no longer read: a run is given no key of the live server"
        HP_PROXY_PORT="${LUPIN_VM_EXPERIMENT_PROXY_PORT:-17999}"
        [[ "$HP_PROXY_PORT" =~ ^[0-9]{4,5}$ ]] || die "LUPIN_VM_EXPERIMENT_PROXY_PORT is not a port: '$HP_PROXY_PORT'"
        HP_PLACEHOLDER="$VM_EXPERIMENT_DIR/placeholder-model-key"
        # A run's container must not reach the metadata server, which hands out the VM account's token. The same address
        # answers the VM's name lookups, so DNS stays and every other TCP connection there is dropped, from the run
        # network only. The rule does not survive a reboot; harness-run then refuses until this verb is run again.
        HP_DROP="set -e
subnet=\$( sudo docker network inspect -f '{{range .IPAM.Config}}{{println .Subnet}}{{end}}' $HP_NETWORK | grep -m1 '^[0-9.]*/[0-9]*\$' ) || { echo 'no IPv4 subnet on $HP_NETWORK' >&2; exit 3; }
rule=\"-s \$subnet -d 169.254.169.254 -p tcp ! --dport 53 -j DROP\"
sudo iptables -C DOCKER-USER \$rule 2>/dev/null || sudo iptables -I DOCKER-USER \$rule
echo METADATA_BLOCKED \$subnet"
        # A rerun after a reboot puts the rule back before anything can refuse, a full disk included. On a VM that has
        # no run network yet there is nothing to cut off, and the rule is added once the database step has made it.
        remote_script "harness-provision block again" "sudo docker network inspect $HP_NETWORK >/dev/null 2>&1 || exit 0
$HP_DROP"
        remote_script "harness-provision check" "set -e
$VM_SPACE_CHECK
for f in $HP_CLONE/$HP_COMPOSE $VM_EXPERIMENT_DIR/variables.env; do
    [ -f \$f ] || { echo \"no \$f: run harness-setup first\" >&2; exit 3; }
done
grep -qx 'DB_PORT=\"$HP_PORT\"' $VM_EXPERIMENT_DIR/variables.env || { echo 'variables.env does not name database port $HP_PORT: give harness-setup and harness-provision the same LUPIN_VM_EXPERIMENT_DB_PORT' >&2; exit 3; }
for n in admin app host test; do
    test -s $HP_SECRETS/db_\${n}_password || { echo \"no $HP_SECRETS/db_\${n}_password: run harness-setup first\" >&2; exit 3; }
done
[ -x \$HOME/.local/bin/uv ] || { echo 'no uv: run install-cli first' >&2; exit 3; }
$HP_READ_REST
for n in $HP_REQUIRED; do
    [ -n \"\$( rest_value \$n )\" ] || { echo \"$REST_CONTAINER does not set \$n\" >&2; exit 3; }
done
key=\$( rest_value LUPIN_MODEL_SERVER_API_KEY_NAME )
case \"\$key\" in *[!A-Za-z0-9._-]*) echo \"not a key name: \$key\" >&2; exit 3 ;; esac
# A key is looked for, never read or copied. A run's container reads it under this login's uid.
[ -f $VM_ROOT/src/conf/keys/\$key ] && [ -s $VM_ROOT/src/conf/keys/\$key ] && [ -r $VM_ROOT/src/conf/keys/\$key ] || { echo \"no readable key \$key at $VM_ROOT/src/conf/keys/\$key\" >&2; exit 3; }
df -h $VM_EXPERIMENT_DIR"
        remote_script "harness-provision venv" "set -e
export PATH=\"\$HOME/.local/bin:\$PATH\"
export UV_CACHE_DIR=$VM_EXPERIMENT_DIR/uv-cache UV_PYTHON_INSTALL_DIR=$VM_EXPERIMENT_DIR/uv-python PLAYWRIGHT_BROWSERS_PATH=$VM_EXPERIMENT_DIR/browsers
cd $HP_CLONE
LUPIN_ROOT=$HP_CLONE bash src/scripts/build-local-venv.sh
.venv/bin/python docker/lupin/scripts/patch-pytest-playwright-visual-snapshot.py
.venv/bin/python -m playwright install chromium
sudo env PYTHONDONTWRITEBYTECODE=1 $HP_CLONE/.venv/bin/python -m playwright install-deps chromium"
        remote_script "harness-provision database" "set -e
cd $HP_CLONE
sudo env LUPIN_VM_EXPERIMENT_DB_PORT=$HP_PORT LUPIN_VM_EXPERIMENT_SECRETS_DIR=$HP_SECRETS docker compose -p lupin-exp -f $HP_COMPOSE up -d --wait $HP_DB"
        remote_script "harness-provision block" "$HP_DROP"
        remote_script "harness-provision roles" "set -e
cd $HP_CLONE
sudo env PYTHONDONTWRITEBYTECODE=1 LUPIN_ROOT=$HP_CLONE PYTHONPATH=src python3 -m cosa.utils.db_roles --app-pw-file $HP_SECRETS/db_app_password --host-pw-file $HP_SECRETS/db_host_password --test-pw-file $HP_SECRETS/db_test_password --psql 'docker exec -i $HP_DB psql -U lupin_dev -d lupin_db_dev' --apply"
        # The run signs in with the login in variables.env. It is tried over the network, where a password is asked for.
        remote_script "harness-provision login" "set -e
value() { sed -n \"s/^\$1=\\\"\\(.*\\)\\\"\$/\\1/p\" $VM_EXPERIMENT_DIR/variables.env; }
PGPASSWORD=\"\$( value LUPIN_TEST_DB_PASSWORD )\" sudo --preserve-env=PGPASSWORD docker exec -e PGPASSWORD $HP_DB psql -h $HP_DB -U \"\$( value LUPIN_TEST_DB_USER )\" -d postgres -tAc 'SELECT 1' >/dev/null || { echo 'the test login in variables.env is refused by $HP_DB: it must be lupin_test with the password of db_test_password' >&2; exit 4; }
echo DATABASE_READY"
        # What a run's container is on this VM. A file of its own, so a later harness-setup does not drop it. The image is
        # the one the app server runs and the uid is the clone owner's. Each key file is mounted by name, so no other is seen.
        remote_script "harness-provision settings" "set -e
$HP_READ_REST
key=\$( rest_value LUPIN_MODEL_SERVER_API_KEY_NAME )
gateway=\$( sudo docker network inspect -f '{{range .IPAM.Config}}{{println .Gateway}}{{end}}' $HP_NETWORK | grep -m1 '^[0-9][0-9.]*\$' ) || { echo 'no IPv4 gateway on $HP_NETWORK' >&2; exit 3; }
echo 'placeholder: the key proxy adds the key' > $HP_PLACEHOLDER
chmod 644 $HP_PLACEHOLDER
printf '%s=\"%s\"\\n' LUPIN_PROXY_ADDRESS \"\$gateway\" LUPIN_PROXY_PORT $HP_PROXY_PORT LUPIN_PROXY_UPSTREAM \"\$( rest_value LUPIN_MODEL_SERVER_URL )\" LUPIN_PROXY_KEY_NAME \"\$key\" > $VM_EXPERIMENT_DIR/proxy.env
mounts=$HP_PLACEHOLDER:/var/lupin/src/conf/keys/\$key:ro
image=\$( sudo docker inspect -f '{{.Config.Image}}' $REST_CONTAINER ) || { echo 'no $REST_CONTAINER container to read the image from: deploy the VM first' >&2; exit 3; }
printf '%s=\"%s\"\\n' LUPIN_REUSE_RUN_NETWORK $HP_NETWORK LUPIN_REUSE_RUN_DB_HOST $HP_DB LUPIN_REUSE_RUN_IMAGE \"\$image\" LUPIN_REUSE_RUN_USER \"\$( id -u ):\$( id -g )\" LUPIN_REUSE_RUN_MEMORY $HP_MEMORY LUPIN_REUSE_RUN_CONFIG_BLOCK '$HP_BLOCK' LUPIN_REUSE_RUN_MOUNTS \"\$mounts\" > $VM_EXPERIMENT_DIR/run-container.env.new
$HP_READ_REST
for n in $HP_REQUIRED $HP_OPTIONAL; do
    v=\$( rest_value \$n )
    [ \$n != LUPIN_MODEL_SERVER_URL ] || v=http://\$gateway:$HP_PROXY_PORT
    [ -n \"\$v\" ] || continue
    case \"\$v\" in *[\\\"\\\\]*) echo \"\$n holds a quote or a backslash, which an environment file cannot carry\" >&2; exit 3 ;; esac
    case \$n in LUPIN_*) p=LUPIN_REUSE_RUN_ENV_ ;; *) p=LUPIN_REUSE_RUN_VERTEX_ ;; esac
    printf '%s%s=\"%s\"\\n' \$p \$n \"\$v\" >> $VM_EXPERIMENT_DIR/run-container.env.new
done
mv -f $VM_EXPERIMENT_DIR/run-container.env.new $VM_EXPERIMENT_DIR/run-container.env"
        ;;

esac
