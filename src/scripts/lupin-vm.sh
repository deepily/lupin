#!/usr/bin/env bash
#
# lupin-vm.sh — SSH / service-control / tunnel wrapper for the cloud-test VM (lupin-host-test).
#
# One wrapper over `gcloud` for the four things Rick does with the remote VM:
#   1. instance lifecycle   (vm-status / vm-start / vm-stop)   — the VM is suspended-by-default
#   2. interactive SSH       (shell / run)                      — over IAP (no public IP)
#   3. app service control   (svc up|down|restart|status|logs)  — docker compose on the VM
#   4. local tunnel          (tunnel [PORT] [VM_PORT])          — bind localhost:PORT -> VM :VM_PORT
#
# Access is IAP-only (no public IP). NOTE: the `tunnel`
# subcommand forwards IAP TCP to VM_PORT (default 7999), which needs a VPC firewall rule allowing
# the IAP range 35.235.240.0/20 -> tcp:VM_PORT (SSH works because tcp:22 already has one; 7999 and
# any other VM-side port may not — one rule PER port). See runbook §"Tunnel firewall" for the
# one-time `gcloud compute firewall-rules create`, or run `lupin-vm.sh firewall open VM_PORT`.
# The ports a fresh VM needs are listed in src/conf/vm-iap-ports.tsv; `firewall ensure` creates them all.
#
# Runbook: src/rnd/v0.1.9/2026.07.22-lupin-host-test-ssh-tunnel-automation.md
#
# Usage:
#   src/scripts/lupin-vm.sh <subcommand> [args]
#   src/scripts/lupin-vm.sh --dry-run <subcommand> [args]   # echo the gcloud line, run nothing
#
# Env:
#   LUPIN_GCP_PROJECT_ID   REQUIRED — GCP project id (no default; abort if unset). e.g. hello-world-foo-423219
#   LUPIN_VM_NAME          optional — instance name (default: lupin-host-test)
#   LUPIN_VM_ZONE          optional — zone          (default: us-central1-a)

set -euo pipefail

# ---- config (overridable via env) ----------------------------------------
VM_NAME="${LUPIN_VM_NAME:-lupin-host-test}"
VM_ZONE="${LUPIN_VM_ZONE:-us-central1-a}"
VM_ROOT="/mnt/lupin-data/lupin"                 # UID-1001-owned on-VM checkout
VM_DISCARD_DIR="/mnt/lupin-data/deploy-discards"  # where a reset deploy saves the VM's uncommitted edits as a patch before discarding them (row 41b836a5)
DISCARD_VM_CHANGES=0                              # --discard-vm-changes on `deploy` sets it; without it a dirty VM tree refuses the reset
VM_PIP_ROOT="/mnt/lupin-data/planning-is-prompting"  # sibling PIP checkout on the VM (push-env exports PLANNING_IS_PROMPTING_ROOT)
VM_DEEPILY_PROJECTS_DIR="/mnt/lupin-data"       # parent of the on-VM checkouts; push-env exports DEEPILY_PROJECTS_DIR (referenced by the shipped alias library)
# Per-machine state deliberately kept OUT of every repo (Rick 2026-08-04). On dev this is a
# SIBLING of the projects dir (…/projects-data); the VM has no such sibling — /mnt/lupin-data IS
# the projects dir — so it nests under the data disk instead. Holds claude-permissions.json.
VM_DEEPILY_DATA_DIR="/mnt/lupin-data/projects-data"
# The gitignored esbuild bundles the pages load from static/dist/. The compose file bind-mounts the VM checkout's
# ./src over the image's, so the image's copy is hidden and the checkout must carry them; git cannot (bug 527fec6e).
# One name per build-*.sh in package.json's "build" script; preflight-vm-lib.sh keeps the same list.
DIST_BUNDLES="multiplexer console doc-podcast explainer-preview"
# The CPU VM (post GPU→CPU downgrade) runs the cloud-GPU topology: model-server on Cloud Run,
# NO local nvidia container. Using cloud-test.yml here recreates a local GPU model-server that
# cannot start on the CPU VM ("could not select device driver nvidia"). Source of truth:
# docker-compose.cloud-gpu.yml + src/rnd/v0.1.9/2026.07.08-cpu-vm-app-restore-runbook.md §3.
COMPOSE_FILE="docker-compose.cloud-gpu.yml"     # CPU VM: Cloud Run model-server, no nvidia
ENV_FILE="cloud-gpu.env"                         # requires LUPIN_MODEL_SERVER_URL (on the VM, git-ignored)
# `docker compose logs/up <name>` take the SERVICE name, NOT the container_name. The service is
# `lupin-rest` (container_name lupin-rest-cloud-gpu) — passing the container name gives
# "no such service". Compose subcommands here use REST_SERVICE.
REST_CONTAINER="lupin-rest-cloud-gpu"            # the :7999 app container; it holds its own database credentials
REST_SERVICE="lupin-rest"                        # compose service name (container_name = lupin-rest-cloud-gpu)
# The destructive-test server (row 8d67e474) is an OVERLAY, so `svc` and `deploy`, which name the base
# file alone, never touch it. Only the `test-server` verb names both files.
TEST_COMPOSE_FILE="docker-compose.vm-test-overlay.yml"   # lupin-rest-test (host :8000) + lupin-pgvector-test
TEST_SERVICES="lupin-pgvector-test lupin-rest-test"
TEST_REST_SERVICE="lupin-rest-test"
TEST_PGVECTOR_CONTAINER="lupin-pgvector-test"
TEST_PORT=8000                                   # in-VM port of the test server (host side of 8000:7999)
# Copy the companion accounts (the tester among them) from the :7999 database into the test database. The export runs
# where the :7999 credentials already are; its output is credential hashes, so it is only ever piped, and psql runs
# quiet in one transaction. `test-server seed-companions`, `test-server up` and `deploy` all run this one line, so a
# rebuilt test database gets its accounts back from whichever door rebuilt it (row 114e469a).
TEST_SEED_EXPORT="sudo docker exec -e LUPIN_ROOT=/var/lupin $REST_CONTAINER python3 /var/lupin/src/scripts/export_test_companions.py"
TEST_SEED_PIPE="set -o pipefail; $TEST_SEED_EXPORT | sudo docker exec -i $TEST_PGVECTOR_CONTAINER psql -U lupin_dev -d lupin_db_test -v ON_ERROR_STOP=1 -q && echo 'companions copied'"
# The Lupin kernel (built in unified-headless-wrapper) refuses to start on a host whose lupin settings lack a key it
# requires, and its own checker knows which keys those are. `kernel-settings-check` sends the settings files of the
# commit about to be deployed to that checker on the VM; `deploy` runs it before anything is touched (row a863ee87).
KERNEL_CHECKOUT="$VM_DEEPILY_PROJECTS_DIR/unified-headless-wrapper"
KERNEL_SETTINGS_CHECKER="src/captures/t15_kernel_settings_for_lupin_files.py"
KERNEL_SETTINGS_BLOCK="Lupin: Testing"
KERNEL_SETTINGS_FILES="src/conf/lupin-app.ini src/conf/lupin-app-splainer.ini src/cosa/config/configuration_manager.py"
TEST_SECRETS_DIR="/etc/lupin/secrets"            # compose secret files; root:<host gid> 0440
TEST_STATE_DIR="/mnt/lupin-data/projects-data/lupin"   # holds flow-ratio and sessions-test
APP_PORT=7999                                    # in-VM app port (docker compose lupin-rest)
# Keep idle SSH-over-IAP sessions alive. Without a keepalive, an idle interactive `shell` (or a
# long `svc logs -f`) gets reaped by the IAP tunnel / NAT idle timeout -> "Failed to send all data
# from [stdin]" + "Broken pipe" + exit 255 (a dropped session while you step away — NOT a stale
# server-side idle value; the gap was a MISSING client keepalive). ssh sends a probe every 60s and
# gives up after 3 unanswered (~3 min). `-oX=Y` is glued (no space) so each --ssh-flag value is a
# single shell token — safe to word-split from the unquoted expansion below.
SSH_KEEPALIVE="--ssh-flag=-oServerAliveInterval=60 --ssh-flag=-oServerAliveCountMax=3"
# The :8001 arbiter is NOT a compose service — it runs HOST-side as a `systemd --user` unit
# (provision-arbiter-on-vm.sh), out-of-band so an app-container bounce never takes it down.
# It is reload=False by design (a watcher must not hot-reload itself), so a code refresh needs
# an explicit restart. `deploy` bounces it after checkout.
ARBITER_SERVICE="lupin-arbiter-app.service"      # host systemd --user unit for the :8001 arbiter
ARBITER_PORT=8001                                # in-VM arbiter port (host systemd --user)

# A harness run on the VM keeps a file here; see refuse_while_held. A test points it elsewhere.
VM_HOLD_DIR="${LUPIN_VM_HOLD_DIR:-/mnt/lupin-data/reuse-experiment/HOLD.d}"
DRY_RUN=0

log()  { echo "[lupin-vm] $*"; }
die()  { echo "[lupin-vm] FATAL: $*" >&2; exit 1; }

usage() {
    cat >&2 <<EOF
lupin-vm.sh — SSH / service / tunnel wrapper for $VM_NAME ($VM_ZONE)

Usage: lupin-vm.sh [--dry-run] <subcommand> [args]

Instance lifecycle:
  vm-status              show RUNNING / STOPPED / SUSPENDED
  vm-start               resume a SUSPENDED instance or start a TERMINATED one (needed before SSH); reports which
  vm-stop                stop the instance (cost control)
  vm-suspend             suspend a RUNNING instance, the state vm-start resumes from

SSH:
  shell                  interactive SSH session (over IAP)
  run "<cmd>"            run one command remotely

App services (docker compose in $VM_ROOT):
  svc status             docker compose ps
  svc up                 up -d
  svc down               down
  svc restart            up -d --force-recreate $REST_SERVICE
  svc logs               logs -f --tail=200 $REST_SERVICE

Destructive-test server (overlay $TEST_COMPOSE_FILE: lupin-rest-test on VM :$TEST_PORT + a local pgvector database):
  push-test-server-secrets
                         write the compose secret files under $TEST_SECRETS_DIR (root:<host gid>, 0440):
                         the app and test role passwords and the tester login come from Secret Manager
                         (lupin-db-password, lupin-db-test-password, lupin-test-mock-jobs-email,
                         lupin-test-mock-jobs-password) with your own gcloud login and travel on stdin;
                         the pgvector admin and lupin_host passwords are generated ON the VM, once.
                         Says only written / unchanged / kept per file. Never prints a value.
  test-server prep       make the two host folders the test server mounts (sessions-test, flow-ratio)
  test-server node-modules  fill the node_modules volume once: npm ci --ignore-scripts in the test image, then esbuild --version from the volume
  test-server seed-companions [--check]
                         copy the companion users and API keys from the :7999 database into the test database, so real
                         logins work on :8000. Runs inside $REST_CONTAINER and pipes into the pgvector container; the :7999
                         password never enters the test container. --check only counts and names missing companions
  test-server up-db      up -d the pgvector container alone; do this before roles, which needs it running
  test-server up         up -d the pgvector container and lupin-rest-test, wait for /health, then copy the companions in
  test-server recreate   up -d --force-recreate --no-deps lupin-rest-test (env, groups or mounts changed)
  test-server down       stop both containers; the database volume stays
  test-server status     docker compose ps for both
  test-server logs       logs -f --tail=200 lupin-rest-test
  test-server refresh    restart lupin-rest-test and poll /health on VM :$TEST_PORT
  test-server idle       venue_idle --port $TEST_PORT ON the VM; its exit code is the answer (0 idle, 1 busy, 2 unknown)
  test-server roles [--apply|--check|--grants-only]
                         db_roles against the local pgvector container (run up-db first): dry run by default; --apply
                         creates the roles and grants, --grants-only repeats the grants after the app
                         has created its tables, --check reads them back (exit 0 clean)
  To reach VM :$TEST_PORT from here (submit-test-suite.py, a browser): firewall open $TEST_PORT, then
    tunnel 18000 $TEST_PORT     (18000 because this host's own :8000 test server holds 8000)
  and use --base-url http://127.0.0.1:18000.

Tunnel:
  tunnel [PORT] [VM_PORT]
                         bind localhost:PORT -> VM :VM_PORT
                         (defaults: PORT=$APP_PORT, VM_PORT=$APP_PORT — VM_PORT does NOT follow PORT)
                         e.g. tunnel 8799        -> localhost:8799 -> VM :$APP_PORT
                              tunnel 8080 8080   -> localhost:8080 -> VM :8080
                         each VM_PORT needs its own IAP rule: firewall open VM_PORT
                         leave running; browse http://localhost:PORT ; Ctrl-C to end

Firewall (one-time — the tunnel needs IAP allowed to the VM-side port):
  firewall status        list all VPC firewall rules (scan sourceRanges for 35.235.240.0/20)
  firewall open [PORT]   allow IAP range -> tcp:PORT (default $APP_PORT); network auto-derived
  firewall ensure        create every missing IAP rule for the ports in src/conf/vm-iap-ports.tsv; says created / present
                         per port and is safe to re-run. A person runs it: auto mode refuses a seat's firewall change
  firewall check         read-only: every port in that file has an IAP rule. Exit 1 when a block-tier port lacks one
                         (7999); a warn-tier port only warns. Prints the ensure line as the remedy. deploy and
                         preflight run it too

Deployment contract (task 47c4801b):
  preflight [pre|post|full]
                         assert the VM's deployment contract: env vars vs src/conf/env-contract.tsv,
                         unversioned payloads vs src/conf/vm-unversioned-manifest.tsv, compose-vs-
                         running mount sets, the Cloud SQL socket ITSELF (not the proxy's self-
                         report), and credential ACCEPTANCE with a wrong-key control.
                         Assert-only — every failure prints an executable remedy.
                         'deploy' runs the pre arm before, and the post arm after, automatically.
  secrets-check          which Secret Manager secrets this script's verbs read (derived from the script itself), and
                         does each have an enabled version? Prints names and the gcloud line you run; never a value.
                         Exit 0 all present, 1 one missing, 2 could not ask. 'deploy' runs it first, as a warning.
  kernel-settings-check [ref]
                         send the ref's lupin settings files (default HEAD) to the kernel's own checker on the VM, in a
                         temporary folder. Exit 0 no fault, 1 a fault named, 3 not checked. 'deploy' runs it first: a
                         fault stops the deploy, a missing or broken checker only warns.
  install-hooks          link the two git hooks (pre-commit, pre-push) on the VM's checkout; 'deploy' runs it
                         after the checkout. Safe to re-run. Leaves a file in the way alone and says so.
  push-unversioned       ship the payloads git cannot deliver (gitignored keys, personal-data maps),
                         driven by src/conf/vm-unversioned-manifest.tsv. Rows with local_path '-'
                         are VM-local and only ASSERTED, never copied.

One-off file upload (SCP a single local file anywhere on the VM):
  push-file <local-file> <remote-path>
                         e.g. push-file ./notes.md $VM_ROOT/notes.md
                              push-file ./x.sh    bin/x.sh          (relative => SSH user's \$HOME)
                              push-file ./x.md    $VM_ROOT/src/rnd/  (trailing / keeps the basename)
                         Absolute targets are staged in /tmp and sudo-installed (the SSH user cannot
                         write root/1001-owned dirs); anything under /mnt/lupin-data is chown 1001:1001.

Sibling repos (the VM has no git creds — archive+SCP a LOCAL checkout):
  push-repo <local-path> [dest-name]
                         copy a local git repo (tracked files @ HEAD) to /mnt/lupin-data/<dest-name>,
                         a sibling of lupin. e.g. push-repo ../planning-is-prompting
                         Writes /mnt/lupin-data/<dest-name>.source-ref: the commit shipped and when.

Update lupin ON the VM (refresh its bundle 'remote' from THIS dev checkout):
  push-bundle [branch] [--checkout]
                         rebuild /mnt/lupin-data/lupin-wip.bundle from this repo's <branch>
                         (default: current branch) + git fetch on the VM. Add --checkout to also
                         point the VM working tree at the branch (else refs update, tree unchanged).
                         Code-sync ONLY — does NOT restart the servers.

Full deploy (bundle -> checkout -> restart BOTH servers -> verify) — RUN FROM THE DEV BOX:
  deploy [branch] [--discard-vm-changes] [--restart-not-before <epoch>]
                         one-shot: push-bundle --checkout, then force-recreate :$APP_PORT $REST_SERVICE
                         (compose) + restart :$ARBITER_PORT arbiter (systemd --user), then probe
                         /health on both. Neither server hot-reloads on the VM, so both are bounced.
                         The restart migrates the database to head at startup; the post arm then checks
                         schema at head. It also: warns on missing Secret Manager secrets first, recreates
                         lupin-rest-test when its container exists (skips when not), and the post arm checks
                         the refresh cron and the overlay (/health :$TEST_PORT, schema, roles, tester login).
                         This is the one command for a server update; push-bundle --checkout alone moves
                         code, restarts nothing and migrates nothing.
                         Build the bundle here where the checkout + GitHub live; the other
                         subcommands (shell/tunnel/svc) are what the laptops run against the VM.
                         COMMITTED work only — the bundle ships the branch's last commit, NOT your
                         working tree. Commit first, or uncommitted/staged/untracked files stay behind.

Dev-box CLI parity (make the VM host feel like your dev box) — RUN FROM THE DEV BOX:
  install-cli             install Claude Code + the Claude Agent SDK on the VM HOST cli. Uses uv to
                          install Python 3.13 (matches the dev box + image), builds the SDK venv on
                          it, symlinks the bundled 'claude'. One-time OAuth is a manual 'claude' run
                          you do afterward. Idempotent.
  install-voice           run src/scripts/install-cosa-voice.sh on the VM, then read the registration
                          back. It removes and re-adds the cosa-voice entry in the VM user's Claude
                          Code config, so any hand-added env on that entry is dropped. It also
                          overwrites the "hooks" key of ~/.claude/settings.json from the repo's
                          template (a .bak-<epoch> copy is kept each run; LUPIN_INSTALL_FORCE_HOOKS=1 on the
                          dev box is passed through, for when the merge refuses), may build ~/.venv-lupin-mcp and
                          add its export to ~/.bashrc, and sends one test notification when the
                          server is up. Needs, in order: a checkout, install-cli, push-env (writes
                          ~/.lupin/config) and push-unversioned (delivers the notification key).
                          The settings block defaults to the block docker-compose.cloud-gpu.yml gives
                          the :7999 container, read from this checkout, so the host spawn gate and
                          the app read one block; set LUPIN_MCP_CONFIG_BLOCK here to register another.
                          It ends by reading the entry back and stops, saying why, if any scope
                          lacks the variable or carries a value that names no settings block.
                          Sessions pick the entry up when they next start. Safe to re-run.
  push-env                sync your shell env: SCP ~/.bash_aliases + ~/.bash_aliases_to_uc.py to
                          the VM, regenerate ~/.bash_aliases_uc there, wire ~/.bashrc to source
                          both AND export VM-correct LUPIN_ROOT + PLANNING_IS_PROMPTING_ROOT +
                          DEEPILY_PROJECTS_DIR + LUPIN_CC_VENV (operator-owned CC venv) +
                          LUPIN_DEV_EMAIL (notify target-user), and
                          create ~/.lupin/config (lupin CLI) if absent. Re-run anytime. Idempotent.
  push-project-id         put LUPIN_GCP_PROJECT_ID (from your shell) into the VM's cloud-gpu.env as the
                          line LUPIN_GCP_PROJECT_ID=. The cloud-gpu compose file requires it and the VM
                          runs compose with --env-file, so without it every svc verb aborts. Keeps the
                          file's owner and mode; says written / unchanged. Recreate the container to apply.
  push-dev-email          put LUPIN_DEV_EMAIL (the operator's address, from LUPIN_VM_DEV_EMAIL as push-env reads
                          it) into the VM's cloud-gpu.env. The cloud-gpu compose file requires it, so the
                          container can name the operator. The address goes on ssh's stdin, never in a
                          command line or this verb's output. Keeps the file's owner and mode; says set /
                          replaced / unchanged. Recreate the container to apply.
  push-test-login         put the test role's password into the VM's cloud-gpu.env as the line
                          LUPIN_TEST_DB_PASSWORD=. Reads Secret Manager lupin-db-test-password with your
                          own gcloud login and sends the value to the VM on stdin: it is never in a
                          command line, a log or this verb's output. Keeps the file's owner and mode,
                          replaces the line if present, appends it if not, and says only set /
                          replaced / unchanged. It does not recreate the container. The Cloud SQL
                          lupin_test role and the template database must already exist.
  push-test-mock-login [local|vm]
                          write the test login the daily vector refresh needs into an owner-only
                          (mode 600) env file at ~/.lupin/reuse-vector-refresh.env on this host (local,
                          the default) or on the VM (vm). Reads Secret Manager lupin-test-mock-jobs-email
                          and lupin-test-mock-jobs-password with your own gcloud login. The values travel
                          on stdin: they are never in a command line, a log or this verb's output. It says
                          only set / replaced / unchanged. The refresh cron line names this
                          file in REUSE_VECTOR_REFRESH_ENV.
  push-jev-key            put the Jev key the reuse tools need on the VM (row a65a6de3). Reads JEV_API_TOASTER
                          from your shell, writes it to the owner-only (mode 600) file ~/.lupin/jev.env on the
                          VM, and adds one line to the VM's ~/.bashrc that sources that file. Without it, cctmx
                          on the VM starts every seat without the key and the reuse tools answer KEY_UNREADABLE.
                          The value travels on stdin: it is never in a command line, a log or this verb's output.
                          It says only set / replaced / unchanged. deploy runs it after the code sync.
  push-dist [commit]    ship the built static/dist bundles (multiplexer, console, doc-podcast, explainer-preview) to the
                          VM checkout, which git cannot carry. With a commit, build them from it in a
                          detached tree and stamp it; deploy does this with the commit it bundled.
                          With none, ship this checkout's own: prints each bundle's build time beside
                          the newest source time (warning only) and refuses any bundle not built here.
  install-refresh-cron [local|vm]
                          install the daily reuse-vector refresh cron lines on this host (local, the
                          default) or on the VM (vm), with nothing set by hand. On the VM it sets
                          LUPIN_ROOT, DEEPILY_DATA_DIR and PLANNING_IS_PROMPTING_ROOT from the known VM
                          paths; locally it needs the last two already set, and says which is missing.
                          The cron lines carry both, because cron never reads ~/.bashrc. The installer
                          refuses, writing nothing, if no Python on the host can import the job. Warns
                          if ~/.lupin/reuse-vector-refresh.env is absent (push-test-mock-login writes it).
                          Ends by printing the cron status. A person runs it, never a Claude seat.

Harness runs:
  harness-setup <branch>
                         put the clone (at the branch's committed tip), the sheet files, sheet-config.json and
                         variables.env in the experiment folder on the VM. Set LUPIN_REUSE_JEV_PACK_SIZE,
                         LUPIN_REUSE_JEV_TOKEN_CEILING first. It makes the experiment database's passwords on the VM. It builds
                         no venv and no database (harness-provision does). It refuses while a hold file is there. It checks that the freeze
                         point of LUPIN_VM_SHEET_FREEZE (default F1) is in the sheet folder it sends.
  harness-provision      after harness-setup and install-cli: build the clone's .venv with
                         Chromium (sudo for its system libraries), start a database server of its own on 127.0.0.1
                         (LUPIN_VM_EXPERIMENT_DB_PORT, default 5433), make its roles and try the test login. A run
                         is given no model key: it calls the key proxy on port LUPIN_VM_EXPERIMENT_PROXY_PORT,
                         default 17999. It
                         refuses while a hold file is there. --dry-run prints every remote command.
  harness-run <run-id> <driver args>
                         start one run on the VM as the unit reuse-run-<run-id>, from the clone in /mnt/lupin-data/reuse-experiment
                         with its variables.env and sheet-config.json. It adds --run-id, --repo-root, --data-root,
                         --hold-dir, --keep-hold-on-failure, --status-dir, --workflow-stamp, --sheet-config and
                         --sheet-freeze (LUPIN_VM_SHEET_FREEZE, default F1) itself. Follow it on the VM with
                         journalctl --user -u reuse-run-<run-id> -f
                         and stop it there with  systemctl --user stop reuse-run-<run-id>
                         A stopped run cleans up after itself for up to LUPIN_VM_STOP_SECONDS (default 900), then it is
                         killed. Either way a last step removes its seats, container, database and hold file, and
                         writes status/<run-id>.end.json in the experiment folder. It refuses while another run holds the VM.
  harness-cleanup <run-id>
                         do that last step by hand, such as after a reboot of the VM. It refuses while the run is alive.

Hold files: while any file is in $VM_HOLD_DIR on the VM, deploy, push-bundle --checkout, push-repo,
push-env, install-voice, svc up|down|restart, vm-stop and vm-suspend refuse and name it. A harness run writes
its own file there; harness-cleanup removes one a crashed run left. LUPIN_VM_HOLD_DIR names another folder.

Env: LUPIN_GCP_PROJECT_ID (required), LUPIN_VM_NAME, LUPIN_VM_ZONE
     LUPIN_VM_DEV_EMAIL (push-env only, required there): the notify target address; read from the
     git-ignored src/scripts/cloud-run.env or the shell, never from this file.

Self-contained: no repo dependencies — copy this one file to any machine with gcloud + IAP access.
EOF
}

# ---- flags ---------------------------------------------------------------
if [ "${1:-}" = "--dry-run" ]; then
    DRY_RUN=1
    shift
fi

SUBCMD="${1:-}"
[ -n "$SUBCMD" ] || { usage; exit 2; }
shift || true

# ---- project id (fail loud — a silent default can act on the wrong project) ----
# VM lifecycle + IAP both take an explicit --project so nothing rides on the ambient
# `gcloud config` project, which may point elsewhere. (This mirrored the same guard in
# deploy-cloud-test.sh, retired 2026-08-26 — row 0d175dac.)
require_project() {
    # --dry-run only prints the command, so it may show a placeholder; --help never gets here.
    if [ "$DRY_RUN" -eq 1 ] && [ -z "$( printenv LUPIN_GCP_PROJECT_ID )" ]; then
        LUPIN_GCP_PROJECT_ID="<LUPIN_GCP_PROJECT_ID>"
        log "LUPIN_GCP_PROJECT_ID is not set; showing a placeholder because this is a --dry-run"
    fi
    : "${LUPIN_GCP_PROJECT_ID:?LUPIN_GCP_PROJECT_ID is not set. Export it first: export LUPIN_GCP_PROJECT_ID=<your-project-id>}"
}

# ---- the operator's address for the VM (push-env and push-dev-email) --------
# The owner's address is NOT in any committed file (Rick, 16 Nov 2026): it comes from LUPIN_VM_DEV_EMAIL in the
# git-ignored src/scripts/cloud-run.env. A variable already exported wins over the file. No fallback. The value is
# checked to be a plain address, because push-env pastes it into a remote shell line and push-dev-email into an
# env file that compose reads. $1 names the verb, so the refusal says what to re-run.
resolve_vm_dev_email() {
    local verb="$1"
    local cloud_file
    cloud_file="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )/cloud-run.env"
    if [ -z "${LUPIN_VM_DEV_EMAIL:-}" ] && [ -r "$cloud_file" ]; then
        LUPIN_VM_DEV_EMAIL="$( sed -n 's/^LUPIN_VM_DEV_EMAIL=//p' "$cloud_file" | tail -1 | tr -d "\"'\r" )"
    fi
    [ -n "${LUPIN_VM_DEV_EMAIL:-}" ] || die "LUPIN_VM_DEV_EMAIL is not set. Add the line LUPIN_VM_DEV_EMAIL=<the notify target address> to $cloud_file (git-ignored) or export it, then re-run $verb."
    case "$LUPIN_VM_DEV_EMAIL" in
        *[!A-Za-z0-9._%+@-]*|*@*@*|@*|*@) die "LUPIN_VM_DEV_EMAIL is not a plain address (letters, digits and . _ % + - around one @); it is pasted into a remote shell line or an env file, so it is refused." ;;
        *@*) ;;
        *)   die "LUPIN_VM_DEV_EMAIL has no @ in it." ;;
    esac
}

# ---- run-or-echo ---------------------------------------------------------
# Prints the exact command, then either runs it (normal) or stops (--dry-run).
runit() {
    log "+ $*"
    if [ "$DRY_RUN" -eq 1 ]; then
        log "(dry-run) not executed"
        return 0
    fi
    "$@"
}

# ---- Secret Manager names this script reads (row c22e5ec1) -----------------
# The names come from this file's own gcloud secret-flag references, not from a list somebody keeps: a verb that
# starts reading a new secret is covered by the next check. Each variable is followed to its assignment, through a
# `for V in $LIST` loop and a `${X:-default}` default. A reference that cannot be resolved fails the whole call,
# so the list cannot shrink quietly. Prints one name per line, sorted, no duplicates.
vm_secret_names() {
    local self="${BASH_SOURCE[0]}" ref src val names="" refs
    refs="$( grep -o -- '--secret="\$[A-Za-z_]*"' "$self" | sed 's/.*\$//; s/"//' | sort -u )" || refs=""
    [ -n "$refs" ] || { echo "vm_secret_names: no --secret= reference found in $self" >&2; return 1; }
    for ref in $refs; do
        src="$( sed -n "s/^[[:space:]]*for $ref in \$\([A-Za-z_]*\);.*/\1/p" "$self" | head -1 )"
        [ -n "$src" ] || src="$ref"
        val="$( sed -n "s/^[[:space:]]*$src=\"\(.*\)\"[[:space:]]*\$/\1/p" "$self" | head -1 | sed 's/^\${[A-Za-z_]*:-\(.*\)}$/\1/' )"
        [ -n "$val" ] || { echo "vm_secret_names: cannot resolve \$$ref to a name in $self" >&2; return 1; }
        names="$names $val"
    done
    printf '%s\n' $names | sort -u
}

# Does each name have an ENABLED version? Names and remedy lines only, never a value. Needs your own gcloud login.
# Returns 0 all present, 1 at least one missing, 2 could not ask (no gcloud, or the names could not be derived).
vm_secrets_check() {
    local names name out missing=0
    names="$( vm_secret_names )" || return 2
    command -v gcloud >/dev/null 2>&1 || { log "gcloud is not on this host, so the Secret Manager secrets are unchecked"; return 2; }
    for name in $names; do
        out="$( gcloud secrets versions list "$name" --project="$LUPIN_GCP_PROJECT_ID" --filter='state=enabled' --limit=1 --format='value(name)' 2>/dev/null )"
        if [ -n "$out" ]; then
            log "[OK]    Secret Manager $name has an enabled version"
        else
            missing=1
            log "[FAIL]  Secret Manager $name is missing, has no enabled version, or your login cannot list it"
            log "        remedy (you run it; the value arrives on stdin): gcloud secrets create $name --project=$LUPIN_GCP_PROJECT_ID --data-file=-   # an existing secret with no enabled version: gcloud secrets versions add $name --project=$LUPIN_GCP_PROJECT_ID --data-file=-"
        fi
    done
    return $missing
}

# ---- remote compose helper ----------------------------------------------
# Builds the `cd $VM_ROOT && sudo docker compose ...` command run over IAP SSH.
remote_compose() {
    local compose_args="$*"
    require_project
    runit gcloud compute ssh "$VM_NAME" \
        --zone="$VM_ZONE" \
        --project="$LUPIN_GCP_PROJECT_ID" \
        --tunnel-through-iap \
        $SSH_KEEPALIVE \
        --command "cd $VM_ROOT && sudo docker compose -f $COMPOSE_FILE --env-file $ENV_FILE $compose_args"
}

# ---- remote compose helper for the test-server overlay ------------------
# Same as remote_compose, but names BOTH compose files, so the overlay's services are in the graph.
remote_test_compose() {
    local compose_args="$*"
    require_project
    runit gcloud compute ssh "$VM_NAME" \
        --zone="$VM_ZONE" \
        --project="$LUPIN_GCP_PROJECT_ID" \
        --tunnel-through-iap \
        $SSH_KEEPALIVE \
        --command "cd $VM_ROOT && sudo docker compose -f $COMPOSE_FILE -f $TEST_COMPOSE_FILE --env-file $ENV_FILE $compose_args"
}

# ---- the kernel's settings check, against a commit of this checkout --------
# $1 = the ref about to be deployed. Sends that ref's settings files (never the working tree) to a temporary folder on
# the VM and runs the kernel's own checker on it, then removes the folder. Nothing in the VM's checkout is touched.
# Exit 0 no fault, or findings while the kernel has its check suspended (a warning counts them); 1 the checker named a
# fault (the deploy stops); 3 not checked: no kernel checker on the VM, or it
# could not run. A breakage in the other repository must not stall every lupin deploy, so 3 only warns.
vm_kernel_settings_check() {
    local ref="${1:-HEAD}" rc rc_ssh out kc_root
    require_project
    # The ref and the paths are read from the checkout this script lives in, as the bundle step does, not the caller's directory.
    kc_root="$( git -C "$( dirname "${BASH_SOURCE[0]}" )" rev-parse --show-toplevel 2>/dev/null )" \
        || die "kernel-settings-check must run from a lupin checkout"
    if [ "$DRY_RUN" -eq 1 ]; then
        log "(dry-run) PRE-deploy kernel settings check: git archive $ref $KERNEL_SETTINGS_FILES | on $VM_NAME, $KERNEL_SETTINGS_CHECKER --check --block \"$KERNEL_SETTINGS_BLOCK\" in $KERNEL_CHECKOUT, against a temporary folder"
        return 0
    fi
    rc_ssh=0   # set -e: the status is read here, not allowed to end the script
    # The archive is written to a temporary file and fed to gcloud from it, never piped. A pipe's writer dies of
    # SIGPIPE when gcloud exits without reading, and pipefail then fails a check that ran (row d3945885). Each command
    # keeps its own exit code: a failed archive is not sent. The file lives in this command substitution's subshell,
    # whose own EXIT trap removes it however that subshell ends, so the caller's traps are untouched.
    out="$(
        ka_tmp="$( mktemp -t lupin-kernel-check.XXXXXX )" || { echo "KERNEL-CHECK: could not make a temporary file"; exit 3; }
        trap 'rm -f "$ka_tmp"' EXIT
        trap 'exit 130' INT TERM HUP
        git -C "$kc_root" archive "$ref" $KERNEL_SETTINGS_FILES > "$ka_tmp" || exit
        gcloud compute ssh "$VM_NAME" \
            --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap $SSH_KEEPALIVE \
            --command "[ -f $KERNEL_CHECKOUT/$KERNEL_SETTINGS_CHECKER ] || { cat >/dev/null; echo 'KERNEL-CHECK: no kernel checker at $KERNEL_CHECKOUT/$KERNEL_SETTINGS_CHECKER'; exit 3; }; d=\$(mktemp -d) && tar -C \$d -xf - && cd $KERNEL_CHECKOUT && python3 $KERNEL_SETTINGS_CHECKER --check --lupin \$d --block '$KERNEL_SETTINGS_BLOCK' 2>&1; rc=\$?; rm -rf \$d; exit \$rc" \
            < "$ka_tmp"
    )" || rc_ssh=$?
    printf '%s\n' "$out"
    # A crash exits 1 too, so the verdict reads the checker's own count line as well as its code (Sam's review).
    . "$kc_root/src/scripts/lib/preflight-vm-lib.sh"
    rc=0; pfv_kernel_check_verdict "$rc_ssh" "$out" >/dev/null || rc=$?
    case "$rc" in
        0) log "[OK]    the kernel's settings check found no fault in $ref" ;;
        4) log "[WARN]  the kernel's settings check is suspended, so it refuses nothing; $ref has $( grep -c '^suspended:' <<< "$out" ) finding(s) it would refuse otherwise (above)"; rc=0 ;;
        1) log "[FAIL]  the kernel's settings check found a fault in $ref (above): the kernel would refuse to start on this deploy" ;;
        *) log "[WARN]  the kernel's settings check did NOT run, or gave no fault count (exit $rc_ssh); $ref is unchecked for the kernel's keys" ;;
    esac
    return "$rc"
}

# ---- hold a deploy's restart until the warned seats have had their time ----
# $1 = epoch second by this host's clock; 0 or a past second waits for nothing.
wait_for_epoch() {
    local wait_s=$(( $1 - $( date +%s ) ))
    if [ "$wait_s" -gt 0 ]; then
        log "waiting ${wait_s}s before the restart: the VM's seats were warned and have until then"
        sleep "$wait_s"
    fi
}

# ---- hold files of a running experiment (plan 3, section 7.4.2, item 4) ----
# A harness run on the VM writes its own file in $VM_HOLD_DIR and removes it at the end. While any file is there,
# every verb that would change or stop the VM refuses and names it. harness-cleanup removes the file a crashed run left.
# A check that cannot be made refuses too, so a stopped VM is started before vm-stop or vm-suspend.
# $1 = the verb. --dry-run contacts nothing. Call after require_project.
refuse_while_held() {
    if [ "$DRY_RUN" -eq 1 ]; then
        log "(dry-run) would refuse '$1' while any file is in $VM_NAME:$VM_HOLD_DIR"
        return 0
    fi
    local out held
    out="$( gcloud compute ssh "$VM_NAME" \
        --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
        --command "if sudo test -e $VM_HOLD_DIR; then sudo find $VM_HOLD_DIR -mindepth 1 -printf 'HELD_BY %p\\n'; fi" </dev/null )" \
        || die "$1 refused: could not look for hold files in $VM_NAME:$VM_HOLD_DIR, so nothing was changed. Is the VM running (vm-start)?"
    held="$( sed -n 's/^HELD_BY //p' <<< "$out" )"
    [ -z "$held" ] && return 0
    die "$1 refused: a run holds $VM_NAME, so nothing was changed. Hold files:
$held
If the run that wrote a file has crashed, a person runs harness-cleanup with the run id, which is the file's name, and then $1 again."
}

# ---- run one script on the VM, or print it under --dry-run ----------------
# $1 = label for the dry-run line, $2 = the remote command. Optional stdin is passed through.
remote_script() {
    require_project
    if [ "$DRY_RUN" -eq 1 ]; then
        log "(dry-run) would run on $VM_NAME: $1. The remote command, which holds no secret:"
        printf '%s\n' "$2" | sed 's/^/    /'
        return 0
    fi
    gcloud compute ssh "$VM_NAME" \
        --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
        $SSH_KEEPALIVE --command "$2"
}

# ---- bundle + fetch (+optional checkout) — the shared code-sync primitive -
# Rebuilds the VM's bundle 'remote' from THIS dev checkout, git-fetches on the VM, and (when
# arg 2 == "checkout") points the VM working tree at the branch. Single source of truth for the
# sync: both `push-bundle` and `deploy` call it, so the plumbing never drifts between them.
# MUST run from inside the lupin checkout (it builds a local `git bundle`), i.e. FROM THE DEV BOX.
#
# COMMITTED WORK ONLY: `git bundle create <file> <branch>` packs the branch's committed tip.
# Working-tree edits, staged-but-uncommitted changes, and untracked files are EXCLUDED by
# construction — nothing in-motion ever ships. ⇒ commit before you deploy, or the VM gets the
# branch's LAST COMMIT, not your live editor state.
#   $1 branch        (empty ⇒ this repo's current branch)
#   $2 mode:
#        ""          fetch-only — refs update, working tree UNCHANGED (push-bundle default)
#        "checkout"  git checkout -B — moves the tree, but ABORTS on any local drift (safe;
#                    push-bundle --checkout). Nothing is discarded.
#        "reset"     git reset --hard FETCH_HEAD then checkout -B — DRIFT-PROOF: forces the
#                    tracked tree to the branch tip, discarding local edits to tracked files and
#                    overwriting colliding untracked files. Does NOT `git clean`, so untracked
#                    non-colliding files (data store, cloud-gpu.env, keys) are PRESERVED. This is
#                    the deploy semantic — a deploy target must mirror the branch. (deploy)
#
# BOTH MOVING MODES STAMP `$VM_ROOT/.deployed-ref` (row c41ec7e6) with the VM's post-move HEAD,
# a UTC timestamp, and `push-bundle-<mode>`. Fetch-only does NOT stamp — no code moved, so there
# is nothing new to record and a fresh timestamp would falsely imply there was.
do_push_bundle() {
    local branch="$1" mode="$2"
    require_project
    local repo_root
    repo_root="$( git -C "$( dirname "${BASH_SOURCE[0]}" )" rev-parse --show-toplevel 2>/dev/null )" \
        || die "must run from inside the lupin git checkout (bundle is built here, on the dev box)"
    [ -n "$branch" ] || branch="$( git -C "$repo_root" rev-parse --abbrev-ref HEAD )"
    # A full ref such as refs/promote/test is fetched by that name; the VM's local branch drops the refs/ prefix.
    local vm_branch="${branch#refs/heads/}"
    vm_branch="${vm_branch#refs/}"
    local vm_bundle="/mnt/lupin-data/lupin-wip.bundle"
    local safe="-c safe.directory=$VM_ROOT"        # root's gitconfig lacks the 1001-owned-repo exception
    log "bundling branch '$branch' from $repo_root"
    local move_desc=""
    case "$mode" in
        checkout) move_desc="; sudo git checkout -B $vm_branch FETCH_HEAD; purge __pycache__ + *.pyc; chown 1001 tree; stamp $VM_ROOT/.deployed-ref = '<vm HEAD sha> <utc ts> push-bundle-checkout'" ;;
        reset)    move_desc="; refuse if the VM tree has uncommitted tracked edits (unless --discard-vm-changes: save patch under $VM_DISCARD_DIR); sudo git reset --hard FETCH_HEAD; sudo git checkout -B $vm_branch FETCH_HEAD; purge __pycache__ + *.pyc; chown 1001 tree; stamp $VM_ROOT/.deployed-ref = '<vm HEAD sha> <utc ts> push-bundle-reset'" ;;
    esac
    if [ "$DRY_RUN" -eq 1 ]; then
        BUNDLED_SHA="$( git -C "$repo_root" rev-parse --verify --quiet "$branch^{commit}" || true )"
        log "(dry-run) git bundle create <tmp> $branch; scp -> VM:/tmp; cp -> $vm_bundle; sudo git fetch origin $branch; chown 1001 .git$move_desc"
        return 0
    fi
    local bundle_tmp
    bundle_tmp="$( mktemp -t lupin-bundle-XXXXXX.bundle )"
    git -C "$repo_root" bundle create "$bundle_tmp" "$branch" || die "git bundle failed"
    # Read the sha from the bundle itself: the ref may move again before the next step, the bundle cannot.
    BUNDLED_SHA="$( git -C "$repo_root" bundle list-heads "$bundle_tmp" | awk 'NR == 1 { print $1 }' )"
    [ -n "$BUNDLED_SHA" ] || die "could not read the bundled commit from $bundle_tmp"
    log "scp bundle -> $VM_NAME:/tmp/lupin-wip.bundle"
    gcloud compute scp "$bundle_tmp" "$VM_NAME:/tmp/lupin-wip.bundle" \
        --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap
    rm -f "$bundle_tmp"
    # Overwrite the bundle in place (admin owns the file), fetch as root with an inline
    # safe.directory, restore .git ownership to 1001. Optional working-tree checkout.
    # PURGE STALE BYTECODE whenever the working tree MOVES (row 70364793, 2026-08-18).
    # git deletes a .py but __pycache__ is gitignored, so the .pyc SURVIVES the checkout.
    # A sibling .pyc (no __pycache__ dir) is then imported sourceless and runs code that
    # exists in no commit and no grep; a __pycache__ orphan is inert but still hides code
    # from every diff and review. Both are removed here, at the one moment we know the
    # tree just changed. Defined ONCE so `checkout` and `reset` cannot drift apart —
    # the same single-source-of-truth reason do_push_bundle exists at all.
    # Detected independently by preflight-vm.sh check B5; this is the prevention, that
    # is the control. Neither replaces the other: prevention that is never verified is
    # how "lupin-vm.sh deploy runs up -d WITHOUT --no-deps" sat in a runbook for a day
    # and then took :7999 down.
    local purge_pyc="sudo find $VM_ROOT/src -name '__pycache__' -type d -prune -exec rm -rf {} + && sudo find $VM_ROOT/src -name '*.pyc' -delete && echo PYCACHE_PURGED"
    # STAMP THE PROVENANCE REF whenever the working tree MOVES (row c41ec7e6, 2026-08-24).
    # `.deployed-ref` is the file the code-sync design (src/rnd/v0.1.9/2026.06.23-gcp-code-sync-to-runtime-design.md
    # §3) promised so that "what is running on the VM?" is one `cat`, not a code-grep. Only
    # deploy-cloud-test.sh ever wrote it (retired 2026-08-26, row 0d175dac), and that was not
    # the script this VM is deployed with — so on 2026-08-24 the stamp read df611aa7 /
    # 2026-07-13 while the VM's tree was at 24f8d88f /
    # 2026-08-17. A stamp that is five weeks behind is worse than no stamp at all: an absent file
    # sends the reader to measure, a stale one sends them to a wrong answer they have no reason
    # to doubt.
    #
    # DERIVED FROM THE VM, NOT FROM INTENT: the SHA is `git rev-parse HEAD` read on the VM AFTER
    # the tree has moved, not the SHA we meant to ship. If any step of the &&-chain above failed,
    # this never runs and the old stamp stays — a stamp is only ever written by a move that
    # actually completed.
    #
    # AXIS FIELD says `push-bundle-<mode>`, deliberately NOT `code`/`deps`. deploy-cloud-test.sh's
    # third field recorded which axis its detector ROUTED to; that script was retired
    # 2026-08-26 (row 0d175dac) and push-bundle runs no such detector —
    # it moves source and never touches deps or the image. Writing `code` here would claim a
    # routing decision that was never made, which is exactly the kind of confident-but-unearned
    # answer this row exists to remove. Readers that want the SHA are unaffected: every one of
    # them takes field 1 — today that is preflight check B6 (pfv_deployed_ref_status).
    local stamp_ref="echo \$( git $safe rev-parse HEAD ) \$( date -u +%FT%TZ ) push-bundle-$mode | sudo tee $VM_ROOT/.deployed-ref >/dev/null && sudo chown 1001:1001 $VM_ROOT/.deployed-ref && echo REF_STAMPED && cat $VM_ROOT/.deployed-ref"
    # DIRTY-TREE GUARD for `reset` (row 41b836a5, 2026-11-17). `git reset --hard` discards every
    # uncommitted edit to a tracked file with no warning: on 2026-11-16 a deploy wiped a doc-viewer
    # scope diff a VM session had applied live, and the repo dropped out of the viewer for 40 minutes.
    # Runs ON THE VM before the reset. Clean tree: no output, the chain goes on. Dirty tree:
    # names each file; WITHOUT --discard-vm-changes it exits non-zero (the &&-chain stops before
    # the reset, nothing is touched); WITH it, it saves `git diff HEAD` (staged + unstaged tracked
    # edits) under $VM_DISCARD_DIR/<utc ts>.diff, names that path, and lets the reset go on.
    # Untracked files are not listed: reset does not remove them, and the VM keeps data/env/keys there.
    # The two INI config files are exempt (Rick, 21 Nov 2026, row 138c1c8f): a deploy always overwrites them with
    # dev's copy. A VM-only setting belongs in the [Lupin: Testing] block of the dev file, never in a hand edit.
    local dirty_guard="dirty=\"\$( sudo git $safe status --porcelain --untracked-files=no -- . ':(exclude)src/conf/lupin-app.ini' ':(exclude)src/conf/lupin-app-splainer.ini' )\"; if [ -n \"\$dirty\" ]; then echo \"VM_DIRTY_TREE: uncommitted changes in $VM_ROOT that a reset would discard:\"; echo \"\$dirty\"; if [ \"$DISCARD_VM_CHANGES\" = 1 ]; then ts=\"\$( date -u +%Y%m%dT%H%M%SZ )\" && sudo mkdir -p $VM_DISCARD_DIR && sudo git $safe diff HEAD | sudo tee $VM_DISCARD_DIR/\$ts.diff >/dev/null && echo \"VM_DIRTY_SAVED: patch at $VM_DISCARD_DIR/\$ts.diff; discarding because --discard-vm-changes was given\"; else echo \"VM_DIRTY_REFUSED: deploy stopped before the reset; commit them, or re-run with --discard-vm-changes to save a patch and discard\"; false; fi; fi"
    local rcmd="cp /tmp/lupin-wip.bundle $vm_bundle && rm -f /tmp/lupin-wip.bundle && cd $VM_ROOT && sudo git $safe fetch origin $branch && sudo chown -R 1001:1001 .git && echo FETCHED && git $safe log --oneline -1 FETCH_HEAD"
    case "$mode" in
        checkout)
            rcmd="$rcmd && sudo git $safe checkout -B $vm_branch FETCH_HEAD && $purge_pyc && sudo chown -R 1001:1001 . && $stamp_ref && echo CHECKED_OUT && git $safe rev-parse --abbrev-ref HEAD" ;;
        reset)
            # DRIFT-PROOF: reset --hard forces the tracked tree to FETCH_HEAD (discards local
            # tracked edits, overwrites colliding untracked), then checkout -B relabels HEAD onto
            # the branch (now clean, so it can't abort). No `git clean` — untracked non-colliding
            # files (data/env/keys) survive.
            rcmd="$rcmd && $dirty_guard && sudo git $safe reset --hard FETCH_HEAD && sudo git $safe checkout -B $vm_branch FETCH_HEAD && $purge_pyc && sudo chown -R 1001:1001 . && $stamp_ref && echo RESET_CHECKED_OUT && git $safe rev-parse --abbrev-ref HEAD" ;;
    esac
    log "refreshing bundle + fetch on VM$( [ -n "$mode" ] && echo " (+$mode)" )"
    gcloud compute ssh "$VM_NAME" \
        --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
        --command "$rcmd"
}

# ---- push-dist helpers ----------------------------------------------------
# Cron's PATH holds no npm when node is installed by nvm, so a scheduled promotion could not build (row 459a500d,
# 29 Nov 2026: "npm: command not found"). With none on PATH, put the highest nvm node version's bin folder first.
resolve_npm_path() {
    command -v npm >/dev/null 2>&1 && return 0
    local dir
    dir="$( ls -d "${HOME:-}"/.nvm/versions/node/v*/bin 2>/dev/null | sort -V | tail -n 1 || true )"
    [ -n "$dir" ] && [ -x "$dir/npm" ] || return 0
    log "npm is not on PATH; using $dir"
    PATH="$dir:$PATH"
}

# Run `npm run build` in a tree, once more if it fails. Both attempts write to this script's own streams, so a
# caller that saves them (the daily promotion's failure file) holds the whole output.
pd_npm_build() {
    local tree="$1" attempt
    resolve_npm_path
    for attempt in 1 2; do
        log "running npm run build in $tree (attempt $attempt of 2)"
        ( cd "$tree" && npm run build ) && return 0
        log "npm run build failed on attempt $attempt"
    done
    return 1
}

# Remove the detached tree push-dist built in. Runs on every exit of that verb.
pd_remove_tree() {
    git -C "$PD_MAIN" worktree remove --force "$PD_TREE" >/dev/null 2>&1 || rm -rf "$PD_TREE"
}

# ---- resolve_pip_root ----------------------------------------------------
# Cron's environment is bare, so a cron deploy has no PLANNING_IS_PROMPTING_ROOT (row 138c1c8f, 21 Nov 2026).
# Prints the variable when it is set. Otherwise prints the planning-is-prompting checkout that sits beside the MAIN lupin
# checkout (git's common dir, so a worktree finds it too), and prints nothing when there is none. Never fails.
resolve_pip_root() {
    if [ -n "${PLANNING_IS_PROMPTING_ROOT:-}" ]; then printf '%s' "$PLANNING_IS_PROMPTING_ROOT"; return 0; fi
    local common beside
    common="$( git -C "${1:-.}" rev-parse --path-format=absolute --git-common-dir 2>/dev/null )" || return 0
    beside="$( dirname "$( dirname "$common" )" )/planning-is-prompting"
    if [ -d "$beside/.git" ]; then printf '%s' "$beside"; fi
    return 0
}

# ---- dispatch ------------------------------------------------------------
case "$SUBCMD" in
    vm-status)
        require_project
        runit gcloud compute instances describe "$VM_NAME" \
            --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" \
            --format='value(status)'
        ;;

    vm-start)
        # The VM is suspended-by-default, and `instances start` refuses a SUSPENDED instance
        # (it needs `resume`); a TERMINATED one needs `start`. Read the state, pick the verb,
        # and say which one ran.
        require_project
        if [ "$DRY_RUN" -eq 1 ]; then
            runit gcloud compute instances describe "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --format='value(status)'
            log "(dry-run) would then: SUSPENDED -> resume, TERMINATED/STOPPED -> start, RUNNING -> nothing"
        else
            VM_STATE="$( gcloud compute instances describe "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --format='value(status)' )" \
                || die "could not read the state of $VM_NAME"
            case "$VM_STATE" in
                SUSPENDED|SUSPENDING)
                    log "$VM_NAME is $VM_STATE: running 'instances resume'"
                    runit gcloud compute instances resume "$VM_NAME" \
                        --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID"
                    ;;
                TERMINATED|STOPPED)
                    log "$VM_NAME is $VM_STATE: running 'instances start'"
                    runit gcloud compute instances start "$VM_NAME" \
                        --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID"
                    ;;
                RUNNING)
                    log "$VM_NAME is already RUNNING: nothing to do"
                    ;;
                *)
                    die "$VM_NAME is in state '${VM_STATE:-unknown}'; not starting it (wait for the transition to finish, then retry)"
                    ;;
            esac
        fi
        ;;

    vm-stop)
        require_project
        refuse_while_held vm-stop
        runit gcloud compute instances stop "$VM_NAME" \
            --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID"
        ;;

    vm-suspend)
        # Put a RUNNING instance back to SUSPENDED, the state vm-start resumes from. The daily test
        # promotion uses it to leave the VM as it found it.
        require_project
        refuse_while_held vm-suspend
        runit gcloud compute instances suspend "$VM_NAME" \
            --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID"
        ;;

    shell)
        require_project
        runit gcloud compute ssh "$VM_NAME" \
            --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
            $SSH_KEEPALIVE
        ;;

    run)
        [ -n "${1:-}" ] || die "run needs a command:  lupin-vm.sh run \"docker ps\""
        require_project
        runit gcloud compute ssh "$VM_NAME" \
            --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
            $SSH_KEEPALIVE \
            --command "$1"
        ;;

    svc)
        action="${1:-}"
        case "$action" in
            up|down|restart) require_project; refuse_while_held "svc $action" ;;
        esac
        case "$action" in
            status)  remote_compose "ps" ;;
            # Bare `up -d` (no service) is the whole-graph bring-up — running socket-init IS
            # correct here, and --no-deps is not even meaningful without a named service.
            up)      remote_compose "up -d" ;;
            down)    remote_compose "down" ;;
            # --no-deps is NOT optional (bug 70794d58) — SAME hazard as `deploy`, which got the
            # fix on 2026-07-26 while this sibling did not. Recreating lupin-rest walks
            # depends_on to cloud-sql-proxy(service_healthy) -> cloudsql-socket-init
            # (service_completed_successfully), re-running its `rm -f /cloudsql/*/.s.PGSQL.5432`
            # — which deletes the socket the ALREADY-RUNNING proxy owns and never re-creates.
            # Measured, isolated compose project: without --no-deps the socket is GONE and the
            # proxy still reports `running health=healthy` (its probe hits :9090 and never
            # touches the socket); with --no-deps the socket survives and socket-init does not
            # re-run. Guarded by src/tests/unit/deploy/test_compose_nodeps_socket_guard.py.
            restart) remote_compose "up -d --no-deps --force-recreate $REST_SERVICE" ;;
            logs)    remote_compose "logs -f --tail=200 $REST_SERVICE" ;;
            *)       die "svc needs one of: status | up | down | restart | logs" ;;
        esac
        ;;

    tunnel)
        local_port="${1:-$APP_PORT}"
        # Second arg is the IN-VM port, default $APP_PORT. It does NOT follow local_port: the
        # runbook documents `tunnel 8799` / `tunnel 6999` as LOCAL-side overrides that still reach
        # VM :7999 (used when 7999 is busy locally), so a same-port default would silently
        # re-point those. Same port both ends is therefore explicit: `tunnel 8080 8080`.
        remote_port="${2:-$APP_PORT}"
        require_project
        # Bind IPv4 127.0.0.1, NOT localhost. On macOS `localhost` resolves to IPv6 ::1 first, and
        # the IAP tunnel mishandles the ::1 local socket -> "OSError: [Errno 9] Bad file descriptor"
        # on every browser connection. Pinning 127.0.0.1 avoids the IPv6 path. Browse http://127.0.0.1:PORT.
        # Even pinned, macOS gcloud still emits benign per-connection "[Errno 9] Bad file descriptor"
        # tracebacks + "Failed to send all data" WARNINGs as the browser opens/closes sockets — the
        # tunnel is fully working. --verbosity=error suppresses that log spam (it is all
        # WARNING-level). Override for debugging:
        #   TUNNEL_VERBOSITY=info src/scripts/lupin-vm.sh tunnel 6999
        # NOTE: a real startup failure ALSO shows as the command exiting WITHOUT a "Listening on port"
        # line (the browser then won't load) — but that absence is not a diagnosis. At `error` the
        # cause is now printed too; see the verbosity note below.
        # `error`, NOT `critical`. The macOS spam this quieting exists for is all
        # WARNING-level, so `error` still suppresses every line of it — but `critical`
        # sits ABOVE error and also swallowed the one message that explains a REFUSED
        # tunnel:
        #   ERROR: ... [4003: 'failed to connect to backend']. (Failed to connect to port N)
        # start-iap-tunnel PRE-TESTS the connection before binding locally ("Testing if
        # tunnel connection works.") and aborts when the VM-side port has no listener.
        # Under `critical` that printed the test line and then returned to the prompt
        # with no reason given — indistinguishable from a silent no-op (2026-08-04,
        # `tunnel 8889 8889` against a port nothing was serving yet).
        local_verbosity="${TUNNEL_VERBOSITY:-error}"
        log "tunnel: 127.0.0.1:$local_port -> $VM_NAME:$remote_port  (browse http://127.0.0.1:$local_port ; Ctrl-C to end; TUNNEL_VERBOSITY=info for full logs)"
        runit gcloud compute start-iap-tunnel "$VM_NAME" "$remote_port" \
            --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" \
            --local-host-port="127.0.0.1:$local_port" \
            --verbosity="$local_verbosity"
        ;;

    firewall)
        # IAP TCP forwarding to :7999 needs a VPC rule allowing the IAP range 35.235.240.0/20
        # -> tcp:PORT. SSH works because tcp:22 already has one. The network is auto-derived from
        # the VM (no manual --network paste); the rule is untagged so it applies to every instance
        # in that network — safe, since the source range is only Google's IAP forwarders.
        action="${1:-status}"
        require_project
        # read-only lookup of the VM's network (basename of the network URL); fine to run in dry-run
        NETWORK="$( gcloud compute instances describe "$VM_NAME" \
            --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" \
            --format='value(networkInterfaces[0].network)' 2>/dev/null )" || NETWORK=""
        NETWORK="${NETWORK##*/}"
        case "$action" in
            status)
                # NOTE: no server-side sourceRanges filter — a CIDR like 35.235.240.0/20 is an
                # invalid list-filter expression. List all rules; scan the sourceRanges column by eye.
                runit gcloud compute firewall-rules list --project="$LUPIN_GCP_PROJECT_ID" \
                    --format="table(name,network,direction,sourceRanges.list(),allowed[].map().firewall_rule().list(),targetTags.list())"
                ;;
            open)
                port="${2:-$APP_PORT}"
                [ -n "$NETWORK" ] || die "could not derive the VM network (is $VM_NAME running / correct project?)"
                log "opening IAP -> tcp:$port on network '$NETWORK'"
                runit gcloud compute firewall-rules create "lupin-iap-$port" \
                    --project="$LUPIN_GCP_PROJECT_ID" --network="$NETWORK" \
                    --direction=INGRESS --action=ALLOW --rules="tcp:$port" \
                    --source-ranges=35.235.240.0/20
                ;;
            ensure|check)
                # The declared ports are src/conf/vm-iap-ports.tsv; the matching logic is the pure
                # pfv_iap_port_states in the preflight lib, so the unit tests cover it without gcloud.
                DEV_ROOT="$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." && pwd )"
                IAP_PORTS_FILE="$DEV_ROOT/src/conf/vm-iap-ports.tsv"
                [ -r "$IAP_PORTS_FILE" ] || die "IAP port list not readable: $IAP_PORTS_FILE"
                PFV_LIB="$DEV_ROOT/src/scripts/lib/preflight-vm-lib.sh"
                [ -r "$PFV_LIB" ] || die "preflight lib not readable: $PFV_LIB"
                # shellcheck source=lib/preflight-vm-lib.sh
                . "$PFV_LIB"
                # Read-only listing, so it runs in a dry run too (the network lookup above does the same).
                IAP_RULES="$( gcloud compute firewall-rules list --project="$LUPIN_GCP_PROJECT_ID" \
                    --format="value(name,direction,disabled,sourceRanges.list(separator=';'),allowed[].map().firewall_rule().list(separator=';'))" )" \
                    || die "could not list the firewall rules of project $LUPIN_GCP_PROJECT_ID"
                iap_rc=0
                IAP_STATES="$( pfv_iap_port_states "$IAP_PORTS_FILE" "$IAP_RULES" )" || iap_rc=$?
                [ "$iap_rc" -le 1 ] || die "could not read the IAP port list $IAP_PORTS_FILE (pfv_iap_port_states exit $iap_rc)"
                if [ "$action" = "ensure" ]; then
                    [ -n "$NETWORK" ] || die "could not derive the VM network (is $VM_NAME running / correct project?)"
                    while IFS='|' read -r iap_port iap_tier iap_state iap_rule; do
                        [ -n "$iap_port" ] || continue
                        if [ "$iap_state" = "PRESENT" ]; then
                            log "firewall ensure: $iap_port present ($iap_rule)"
                        else
                            runit gcloud compute firewall-rules create "lupin-iap-$iap_port" \
                                --project="$LUPIN_GCP_PROJECT_ID" --network="$NETWORK" \
                                --direction=INGRESS --action=ALLOW --rules="tcp:$iap_port" \
                                --source-ranges=35.235.240.0/20
                            if [ "$DRY_RUN" -eq 1 ]; then log "firewall ensure: $iap_port would be created (lupin-iap-$iap_port)"
                            else log "firewall ensure: $iap_port created (lupin-iap-$iap_port)"; fi
                        fi
                    done <<< "$IAP_STATES"
                else
                    iap_missing=0
                    while IFS='|' read -r iap_port iap_tier iap_state iap_rule; do
                        [ -n "$iap_port" ] || continue
                        if [ "$iap_state" = "PRESENT" ]; then
                            log "[OK]    IAP rule for tcp:$iap_port ($iap_rule)"
                        elif [ "$iap_tier" = "block" ]; then
                            log "[FAIL]  no IAP rule for tcp:$iap_port (blocking)"; iap_missing=1
                        else
                            log "[WARN]  no IAP rule for tcp:$iap_port"
                        fi
                    done <<< "$IAP_STATES"
                    if grep -q '|ABSENT|' <<< "$IAP_STATES"; then
                        log "remedy: LUPIN_GCP_PROJECT_ID=$LUPIN_GCP_PROJECT_ID src/scripts/lupin-vm.sh firewall ensure"
                    fi
                    [ "$iap_missing" -eq 0 ] || exit 1
                fi
                ;;
            *) die "firewall needs: status | open [PORT] | ensure | check" ;;
        esac
        ;;

    push-file)
        # One-line upload of a SINGLE local file to an arbitrary path on the VM, over the same
        # IAP-only SCP path everything else here uses. Complements push-repo (whole checkout) and
        # push-bundle (git refs): this is the "just get this one file over there" primitive.
        #
        #   push-file <local-file> <remote-path>
        #
        # Target routing — the SSH user is NOT root and NOT uid 1001, so it can only write its own
        # $HOME. Two paths, chosen by the shape of <remote-path>:
        #   relative / '~/...'  -> scp writes it DIRECTLY (lands under the SSH user's home)
        #   absolute '/...'     -> staged in /tmp, then `sudo install`ed to the target (a direct scp
        #                          to e.g. $VM_ROOT would fail "Permission denied")
        # Files landing under $VM_DEEPILY_PROJECTS_DIR get chown 1001:1001 — the UID that owns the
        # on-VM checkouts — so the app container (and the checkout's own tooling) can read them.
        # NOTE: quote a '~/...' target ('~/x.md'), else your LOCAL shell expands it to /home/<you>.
        LOCAL_FILE="${1:-}"
        REMOTE_PATH="${2:-}"
        [ -n "$LOCAL_FILE" ] && [ -n "$REMOTE_PATH" ] \
            || die "push-file needs a source AND a target:  lupin-vm.sh push-file ./notes.md $VM_ROOT/notes.md"
        [ -f "$LOCAL_FILE" ] || die "not a readable local file: $LOCAL_FILE  (push-file takes ONE file; use push-repo for a checkout)"
        require_project
        # A trailing slash means "into this directory" — keep the local basename.
        case "$REMOTE_PATH" in
            */) REMOTE_PATH="$REMOTE_PATH$( basename "$LOCAL_FILE" )" ;;
        esac
        case "$REMOTE_PATH" in
            /*)
                REMOTE_DIR="$( dirname "$REMOTE_PATH" )"
                STAGE="/tmp/lupin-pushfile-$$-$( basename "$LOCAL_FILE" )"
                # chown only under the data disk; elsewhere (/etc, /opt, ...) leave root ownership.
                CHOWN_CMD="true"
                case "$REMOTE_PATH" in
                    "$VM_DEEPILY_PROJECTS_DIR"/*) CHOWN_CMD="sudo chown 1001:1001 $REMOTE_PATH" ;;
                esac
                if [ "$DRY_RUN" -eq 1 ]; then
                    log "(dry-run) gcloud compute scp $LOCAL_FILE $VM_NAME:$STAGE; then on VM: sudo mkdir -p $REMOTE_DIR && sudo install -m 644 $STAGE $REMOTE_PATH && rm -f $STAGE && $CHOWN_CMD"
                else
                    log "scp $LOCAL_FILE -> $VM_NAME:$STAGE (staging)"
                    gcloud compute scp "$LOCAL_FILE" "$VM_NAME:$STAGE" \
                        --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap
                    log "installing -> $REMOTE_PATH"
                    gcloud compute ssh "$VM_NAME" \
                        --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                        --command "sudo mkdir -p $REMOTE_DIR && sudo install -m 644 $STAGE $REMOTE_PATH && rm -f $STAGE && $CHOWN_CMD && echo UPLOADED && ls -l $REMOTE_PATH"
                fi
                ;;
            *)
                # Home-relative (or a quoted '~/...') — scp can write it directly, no sudo needed.
                log "scp $LOCAL_FILE -> $VM_NAME:$REMOTE_PATH (SSH user's home)"
                runit gcloud compute scp "$LOCAL_FILE" "$VM_NAME:$REMOTE_PATH" \
                    --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap
                ;;
        esac
        ;;

    push-repo)
        # Copy a LOCAL git checkout onto the VM data disk as a sibling of lupin, via archive+SCP
        # (the same auth-free pattern lupin itself was deployed with). The VM has no git creds /
        # SSH key, so a direct `git clone` of a private repo can't work there — this side-steps that.
        # Captures tracked files at HEAD (no .git, no untracked). Lands at /mnt/lupin-data/<name>.
        # The folder is emptied IN PLACE and the archive extracted into it, never removed and remade:
        # a running container's bind mount holds the folder's inode, so a new folder leaves every
        # container that mounts it reading the old, deleted, empty one until it is recreated
        # (5 Dec 2026: the 16:00 promotion's preflight found planning-is-prompting mounted but empty).
        LOCAL_PATH="${1:-}"
        [ -n "$LOCAL_PATH" ] || die "push-repo needs a local repo path:  lupin-vm.sh push-repo /path/to/repo [dest-name]"
        [ -d "$LOCAL_PATH/.git" ] || die "$LOCAL_PATH is not a git checkout (no .git)"
        DEST_NAME="$( basename "$LOCAL_PATH" )"
        [ $# -ge 2 ] && DEST_NAME="$2"
        # The name becomes $DATA_ROOT/<name>, which the remote command empties. Refuse, before any remote
        # command, anything but one plain folder name: "." would empty the whole data root, Lupin's checkout
        # included, and "..", a slash, a blank or a shell character would reach outside it or into the command.
        case "$DEST_NAME" in
            ""|.|..|*[!A-Za-z0-9._-]*) die "push-repo: destination '$DEST_NAME' is not one plain folder name (letters, digits, '.', '_' or '-'; not '.' or '..'), so nothing was sent" ;;
        esac
        DATA_ROOT="/mnt/lupin-data"
        require_project
        refuse_while_held push-repo
        # One commit for the archive and for the stamp, so a commit made during the push cannot split them.
        SOURCE_SHA="$( git -C "$LOCAL_PATH" rev-parse --verify HEAD )" || die "push-repo: $LOCAL_PATH has no commit at HEAD"
        # The shipped tree has no .git, so this file beside it is how the VM knows what it holds.
        STAMP="$DATA_ROOT/$DEST_NAME.source-ref"
        TARBALL="$( mktemp -t "lupin-pushrepo-XXXXXX.tar.gz" )"
        log "archiving $LOCAL_PATH @ HEAD -> $DEST_NAME.tar.gz"
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would: git archive HEAD | gzip; gcloud compute scp -> VM:/tmp; sudo tar -xz into $DATA_ROOT/.push-staging-$DEST_NAME; only then empty $DATA_ROOT/$DEST_NAME in place and move the staged entries in; chown 1001; stamp $STAMP = '$SOURCE_SHA <utc ts> push-repo'"
        else
            git -C "$LOCAL_PATH" archive --format=tar --prefix="$DEST_NAME/" "$SOURCE_SHA" | gzip > "$TARBALL" \
                || die "git archive failed"
            log "scp -> $VM_NAME:/tmp/$DEST_NAME.tar.gz"
            gcloud compute scp "$TARBALL" "$VM_NAME:/tmp/$DEST_NAME.tar.gz" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap
            # The archive is extracted into a staging folder beside the destination first. Only a clean extract empties
            # the destination (in place, so its inode survives) and moves the staged entries in, each a rename on one
            # disk. A bad archive therefore leaves the existing copy as it was, where it used to leave it empty.
            STAGE="$DATA_ROOT/.push-staging-$DEST_NAME"
            DEST="$DATA_ROOT/$DEST_NAME"
            log "extracting on VM into $STAGE, then into $DEST, emptied in place so its inode survives (owner 1001)"
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                --command "sudo rm -rf $STAGE && sudo mkdir -p $STAGE && if ! sudo tar -xzf /tmp/$DEST_NAME.tar.gz -C $STAGE --strip-components=1; then sudo rm -rf $STAGE; rm -f /tmp/$DEST_NAME.tar.gz; echo 'EXTRACT FAILED $DEST: the existing copy was left as it was'; exit 1; fi && sudo mkdir -p $DEST && sudo rm -f $STAMP && sudo find $DEST -mindepth 1 -delete && sudo find $STAGE -mindepth 1 -maxdepth 1 -exec mv -t $DEST {} + && sudo rmdir $STAGE && sudo chown -R 1001:1001 $DEST && echo $SOURCE_SHA \$( date -u +%FT%TZ ) push-repo | sudo tee $STAMP >/dev/null && sudo chown 1001:1001 $STAMP && rm -f /tmp/$DEST_NAME.tar.gz && echo INSTALLED $DEST && ls -ld $DEST"
            rm -f "$TARBALL"
        fi
        ;;

    push-bundle)
        # Refresh the VM's git "remote" (a local bundle file) from THIS dev checkout, so a plain
        # `git fetch`/`pull` on the VM sees current commits. The VM has no GitHub creds, so its origin
        # is /mnt/lupin-data/lupin-wip.bundle — a portable, offline stand-in for a remote. We rebuild
        # that file here (where GitHub + the current code live) and ship it over.
        #
        #   push-bundle [branch] [--checkout]
        #     branch     defaults to this repo's current branch
        #     --checkout ALSO points the VM working tree at the branch (git checkout -B). WITHOUT it,
        #                the fetch only updates refs — the VM's working tree/branch is UNCHANGED
        #                (answering "does the branch get checked out?": no, not unless you ask).
        #
        # NOTE: push-bundle syncs CODE only; it does NOT restart the servers. For a full
        # code-and-restart cycle (checkout + bounce :7999 + :8001 + verify), use `deploy`.
        DO_CHECKOUT=""
        BRANCH=""
        for a in "$@"; do
            case "$a" in
                --checkout) DO_CHECKOUT="checkout" ;;
                --*)        die "push-bundle: unknown flag $a" ;;
                *)          # REFUSE a second positional rather than dropping it (2026-08-24).
                            # The mode is a FLAG. `push-bundle <branch> checkout` used to send
                            # `checkout` through here, find BRANCH already set, and discard it —
                            # exit 0, tree never moved. A mistyped `--flag` died loudly one line
                            # above while a plausible bare word ran and did nothing, and the only
                            # tell was a missing tail on the dry-run plan, i.e. invisible on the
                            # live run where it costs something.
                            if [ -z "$BRANCH" ]; then
                                BRANCH="$a"
                            else
                                die "push-bundle: unexpected argument '$a' — the mode is a FLAG, not a positional. Did you mean: push-bundle $BRANCH --checkout"
                            fi ;;
            esac
        done
        if [ -n "$DO_CHECKOUT" ]; then require_project; refuse_while_held "push-bundle --checkout"; fi
        do_push_bundle "$BRANCH" "$DO_CHECKOUT"
        # POST-checkout preflight (row 4aa2b9d5). ONLY when the working tree actually
        # MOVED — a fetch-only run changes no code, so there is nothing new to assert
        # and an arm there would be noise that teaches people to skip the flag's output.
        #
        # WHY THIS VERB NEEDED AN ARM AT ALL: `--checkout` lands new code WITHOUT
        # restarting the servers — that is its entire purpose. main.py migrates to head
        # at startup, so every path through a restart closes the code-newer-than-schema
        # window by construction. This path skips it. Post-checkout a VM can serve code
        # that SELECTs a column its database does not have.
        #
        # `--phase post` and not `pre`: HEAD has just changed, so B-parity is meaningful
        # now (it is skipped in `pre` precisely because the ref is about to move), and
        # the D-tier app probes are measuring a server that is NOT about to restart —
        # which is the whole hazard here.
        #
        # NOT FATAL, deliberately. The code is already on the box by the time this runs;
        # aborting would leave the operator with a moved tree and a non-zero exit and no
        # more information than the report already gave them. `deploy`'s PRE arm aborts
        # because nothing has been touched yet; this one reports.
        if [ -n "$DO_CHECKOUT" ] && [ "$DRY_RUN" -eq 1 ]; then
            # A DRY RUN MUST NOT CONTACT THE VM (2026-08-24). do_push_bundle honours
            # DRY_RUN and returns before opening a connection, but this arm sits OUTSIDE
            # it at subcommand level and was guarded only on DO_CHECKOUT — so
            # `--dry-run … --checkout` opened an IAP tunnel and ran 59 assertions against
            # the live VM, under a log line claiming the tree had moved when nothing had.
            # Sibling `deploy` already guards its structurally identical remote call.
            # Read-only, so nothing was damaged; a dry run that misstates its own contract
            # is still worth closing, because it is what you reach for when unsure.
            #
            # It SAYS what it would do rather than going silent: skipping the arm without
            # a word would leave the operator unaware the real run preflights at all,
            # trading a dishonest dry run for an incomplete one.
            log "(dry-run) POST-checkout preflight on VM: bash src/scripts/preflight-vm.sh --phase post"
        elif [ -n "$DO_CHECKOUT" ] && [ "${LUPIN_SKIP_PREFLIGHT:-0}" != "1" ]; then
            log "POST-checkout preflight (--phase post) — the tree moved without a restart"
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                $SSH_KEEPALIVE \
                --command "cd $VM_ROOT && bash src/scripts/preflight-vm.sh --phase post" \
                || log "POST-checkout preflight reported BLOCKING failures (above). The code IS on the box; nothing was rolled back. If it reported SCHEMA DRIFT, the app has new code against an older schema — restart the container so main.py migrates, or run: lupin-vm.sh deploy"
        elif [ -n "$DO_CHECKOUT" ]; then
            log "POST-checkout preflight SKIPPED (LUPIN_SKIP_PREFLIGHT=1)"
        fi
        ;;

    deploy)
        # A step listed here failed without stopping the deploy; the deploy then exits DEPLOY_EXIT_STEP_FAILED at its end.
        # 6 is used by no other path of this script: 1 is die, 2 usage, and 3, 4 and 5 are remote refusals of other verbs.
        DEPLOY_FAILURES=()
        DEPLOY_EXIT_STEP_FAILED=6
        # FULL deploy — the one-shot code-and-restart cycle. Runs FROM THE DEV BOX (it builds a
        # local `git bundle`, which needs the checkout + GitHub that live here). Steps:
        #   1. bundle THIS branch -> ship -> git fetch + checkout on the VM (moves the bind-mounted
        #      ./src that both servers serve),
        #   2. restart :7999 lupin-rest (docker compose force-recreate) — LUPIN_ENV=testing means
        #      uvicorn --reload is OFF on the VM, so a checkout alone does NOT pick up new code,
        #   3. restart :8001 arbiter (host `systemd --user` unit — reload=False by design),
        #   4. verify: print the checked-out HEAD and probe /health on :7999 and :8001.
        #
        #   deploy [branch] [--discard-vm-changes] [--restart-not-before <epoch>]   branch defaults to this repo's current branch
        #   --restart-not-before: wait, just before step 2, until this host's clock reads that epoch second. The test
        #   promotion warned the VM's seats and gives them until then (row ef5023d9).
        require_project
        DEPLOY_BRANCH=""
        RESTART_NOT_BEFORE=0
        while [ "$#" -gt 0 ]; do
            case "$1" in
                --discard-vm-changes) DISCARD_VM_CHANGES=1 ;;
                --restart-not-before)
                    case "${2:-}" in ''|*[!0-9]*) die "deploy: --restart-not-before needs an epoch second, got '${2:-}'" ;; esac
                    RESTART_NOT_BEFORE="$2"; shift ;;
                --*)                  die "deploy: unknown flag $1" ;;
                *)                    DEPLOY_BRANCH="$1" ;;
            esac
            shift
        done
        refuse_while_held deploy
        # 0. PRE-flight (Rick's ruling 2026-07-26 — run BOTH arms). Answers "is this VM fit
        #    to deploy onto?" BEFORE anything is touched. Skips B-parity (HEAD is about to
        #    change) and D (the server is about to restart). A blocking failure here aborts
        #    the deploy; set LUPIN_SKIP_PREFLIGHT=1 to override deliberately.
        #    Running both arms is what distinguishes "the deploy broke it" from "it was
        #    already broken" — the diagnosis that cost five minutes of bisection on 07-26.
        # 0-secrets. Secret Manager has what the later verbs read (row c22e5ec1). Advisory: a missing secret stops
        #     no deploy step, only a later push-test-server-secrets, so it warns, names the line a person runs and goes on.
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) PRE-deploy secret check: lupin-vm.sh secrets-check"
        elif [ "${LUPIN_SKIP_PREFLIGHT:-0}" != "1" ]; then
            vm_secrets_check || log "WARN: the Secret Manager check above found a problem; the deploy goes on. Fix it before push-test-server-secrets."
        fi
        # 0-kernel. The commit about to be deployed carries every setting the kernel requires (row a863ee87). A fault the
        #     kernel's checker names stops the deploy; a checker that is missing or cannot run warns and the deploy goes on.
        if [ "${LUPIN_SKIP_PREFLIGHT:-0}" != "1" ]; then
            kc_rc=0; vm_kernel_settings_check "${DEPLOY_BRANCH:-HEAD}" || kc_rc=$?
            [ "$kc_rc" -eq 1 ] && die "PRE-deploy kernel settings check FAILED — add the key it names to src/conf, commit, and re-run; or re-run with LUPIN_SKIP_PREFLIGHT=1 to override."
            if [ "$kc_rc" -eq 3 ]; then log "WARN: the kernel's settings were NOT checked (above); the deploy goes on."; fi
        fi
        # 0a. The cloud-gpu compose file requires LUPIN_GCP_PROJECT_ID and the VM runs compose with
        #     --env-file, which drops the shell's environment. A VM whose cloud-gpu.env lacks the line aborts
        #     every compose call, the preflight's own included, so write it before anything else runs.
        #     Fatal on failure: nothing after this can work without it (row d3550878).
        PP_ARGS=( push-project-id )
        [ "$DRY_RUN" -eq 1 ] && PP_ARGS=( --dry-run push-project-id )
        bash "${BASH_SOURCE[0]}" "${PP_ARGS[@]}" \
            || die "could not put LUPIN_GCP_PROJECT_ID in the VM's $ENV_FILE; every compose call there would abort. Fix that, then re-run."
        # 0a'. The same holds for LUPIN_DEV_EMAIL, which the compose file requires too (row 5f745612). Fatal for the
        #      same reason: without the line every compose call on the VM aborts.
        DE_ARGS=( push-dev-email )
        [ "$DRY_RUN" -eq 1 ] && DE_ARGS=( --dry-run push-dev-email )
        bash "${BASH_SOURCE[0]}" "${DE_ARGS[@]}" \
            || die "could not put LUPIN_DEV_EMAIL in the VM's $ENV_FILE; every compose call there would abort. Fix that, then re-run."
        # 0b. The dev-side IAP firewall check (read-only): a VM whose :7999 rule is gone cannot be reached or tunnelled.
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) PRE-deploy IAP firewall check: lupin-vm.sh firewall check"
        elif [ "${LUPIN_SKIP_PREFLIGHT:-0}" != "1" ]; then
            log "PRE-deploy IAP firewall check"
            bash "${BASH_SOURCE[0]}" firewall check \
                || die "PRE-deploy IAP firewall check FAILED — a blocking port has no rule. Run the remedy line above, or re-run with LUPIN_SKIP_PREFLIGHT=1 to override."
        fi
        if [ "$DRY_RUN" -eq 1 ]; then
            # --dry-run prints and runs nothing; this step goes over IAP SSH, so it must not run.
            log "(dry-run) PRE-deploy preflight on VM: bash src/scripts/preflight-vm.sh --phase pre"
        elif [ "${LUPIN_SKIP_PREFLIGHT:-0}" != "1" ]; then
            log "PRE-deploy preflight (--phase pre)"
            if ! gcloud compute ssh "$VM_NAME" \
                    --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                    $SSH_KEEPALIVE \
                    --command "cd $VM_ROOT && bash src/scripts/preflight-vm.sh --phase pre"; then
                die "PRE-deploy preflight FAILED — the VM is not fit to deploy onto. Fix the blocking items above, or re-run with LUPIN_SKIP_PREFLIGHT=1 to override."
            fi
        else
            log "PRE-deploy preflight SKIPPED (LUPIN_SKIP_PREFLIGHT=1)"
        fi
        # 1. sync code + FORCE the working tree to the branch (reset --hard; drift-proof, since a
        #    deploy target must mirror the branch and may have drifted). Preserves untracked
        #    data/env/keys — no git clean.
        do_push_bundle "$DEPLOY_BRANCH" "reset"
        # 1b. The VM's planning-is-prompting copy is a push-repo snapshot, and the refresh cron's lock module
        #     (workflow/scripts/crontab_lock.py) arrived in it after the first snapshot. Refresh it from the
        #     local checkout at its HEAD. A failure does not stop the deploy, because the code is already reset and
        #     the servers restart below; it is recorded, and the deploy exits DEPLOY_EXIT_STEP_FAILED at its end.
        #     LUPIN_SKIP_PIP_SYNC=1 skips it.
        PLANNING_IS_PROMPTING_ROOT="$( resolve_pip_root "$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." && pwd )" )"
        if [ "${LUPIN_SKIP_PIP_SYNC:-0}" = "1" ]; then
            log "planning-is-prompting sync SKIPPED (LUPIN_SKIP_PIP_SYNC=1)"
        elif [ -z "${PLANNING_IS_PROMPTING_ROOT:-}" ] || [ ! -d "$PLANNING_IS_PROMPTING_ROOT/.git" ]; then
            log "WARN: PLANNING_IS_PROMPTING_ROOT is not a git checkout here, so the VM's planning-is-prompting copy was NOT refreshed"
        else
            log "refreshing the VM's planning-is-prompting from $PLANNING_IS_PROMPTING_ROOT @ $( git -C "$PLANNING_IS_PROMPTING_ROOT" rev-parse --short HEAD )"
            PIP_SYNC_ARGS=( push-repo "$PLANNING_IS_PROMPTING_ROOT" "$( basename "$VM_PIP_ROOT" )" )
            [ "$DRY_RUN" -eq 1 ] && PIP_SYNC_ARGS=( --dry-run "${PIP_SYNC_ARGS[@]}" )
            bash "${BASH_SOURCE[0]}" "${PIP_SYNC_ARGS[@]}" || {
                log "FAILED: the planning-is-prompting refresh; the VM copy may be stale (the refresh cron needs its crontab_lock.py)"
                DEPLOY_FAILURES+=( "the planning-is-prompting refresh (step 1b)" )
            }
        fi
        # 1b2. The VM's seats read ~/.claude/CLAUDE.md, so it must be the global CLAUDE.md of the planning-is-prompting
        #      checkout this deploy just refreshed (Rick, 21 Nov 2026, row 138c1c8f). Same loud-warning rule as 1b.
        #      The preflight's global CLAUDE.md check (B12) asserts it afterwards.
        if [ "${LUPIN_SKIP_PIP_SYNC:-0}" = "1" ]; then
            log "global CLAUDE.md sync SKIPPED (LUPIN_SKIP_PIP_SYNC=1)"
        elif [ -z "${PLANNING_IS_PROMPTING_ROOT:-}" ] || [ ! -f "$PLANNING_IS_PROMPTING_ROOT/global/CLAUDE.md" ]; then
            log "WARN: no global/CLAUDE.md under PLANNING_IS_PROMPTING_ROOT, so the VM's ~/.claude/CLAUDE.md was NOT refreshed"
        else
            log "pushing $PLANNING_IS_PROMPTING_ROOT/global/CLAUDE.md to the VM's ~/.claude/CLAUDE.md"
            if [ "$DRY_RUN" -eq 1 ]; then
                log "(dry-run) on VM: mkdir -p ~/.claude; then push-file global/CLAUDE.md '~/.claude/CLAUDE.md'"
            else
                { bash "${BASH_SOURCE[0]}" run "mkdir -p ~/.claude" \
                    && bash "${BASH_SOURCE[0]}" push-file "$PLANNING_IS_PROMPTING_ROOT/global/CLAUDE.md" '~/.claude/CLAUDE.md'; } \
                    || log "WARN: the global CLAUDE.md push FAILED; the VM's seats may run on stale global rules"
            fi
        fi
        # 1b3. The VM's seats need the Jev key, which git cannot carry (row a65a6de3). Same loud-warning rule as 1b: the app
        #      deploy is unaffected, the reuse tools are not. The preflight's Jev key check (B13) asserts it afterwards.
        JK_ARGS=( push-jev-key )
        [ "$DRY_RUN" -eq 1 ] && JK_ARGS=( --dry-run push-jev-key )
        bash "${BASH_SOURCE[0]}" "${JK_ARGS[@]}" \
            || log "WARN: push-jev-key FAILED; seats started on the VM will have no Jev key and the reuse tools will answer KEY_UNREADABLE"
        # 1c. The pages load gitignored bundles from static/dist/, and the VM's bind mount hides the image's copy,
        #     so ship them from the local build. A failure is a loud warning: the app deploy is unaffected, the pages are not.
        #     Built from the commit that was bundled, never from the checkout's live HEAD, which can move mid-run.
        DIST_SYNC_ARGS=( push-dist "$BUNDLED_SHA" )
        [ "$DRY_RUN" -eq 1 ] && DIST_SYNC_ARGS=( --dry-run push-dist "$BUNDLED_SHA" )
        bash "${BASH_SOURCE[0]}" "${DIST_SYNC_ARGS[@]}" \
            || log "WARN: push-dist FAILED; pages that load a bundle from static/dist (the doc viewer's podcast button) may be missing on the VM"
        # 2-4. restart both servers, then verify. `systemctl --user` needs XDG_RUNTIME_DIR wired
        #      up for the non-interactive SSH session; the arbiter bounce is best-effort (a failure
        #      is warned, not fatal) and the :8001 /health probe is the real proof it came back.
        RESTART_CMD="set -e
cd $VM_ROOT
echo '== [1/3] restart :$APP_PORT $REST_SERVICE (docker compose) =='
# --no-deps is NOT optional (bug 70794d58, took :7999 down 2026-07-26). Without it,
# compose re-runs cloudsql-socket-init, whose \`rm -f /cloudsql/*/.s.PGSQL.5432\` DELETES
# the live socket the already-running proxy owns. The proxy binds once at start and never
# re-creates it, so every app connect then fails \"No such file or directory\" and lupin-rest
# crash-loops — while \`docker ps\` still reads \"healthy\", because the proxy healthcheck
# probes :9090 and never touches the socket. The hand-run recreate on 2026-07-25 passed
# --no-deps for exactly this reason; this automated path did not, and the runbook had
# already written \"Filing recommended\" about it a day before it bit.
sudo docker compose -f $COMPOSE_FILE --env-file $ENV_FILE up -d --no-deps --force-recreate $REST_SERVICE
echo '== [2/3] restart :$ARBITER_PORT arbiter ($ARBITER_SERVICE, systemd --user) =='
export XDG_RUNTIME_DIR=/run/user/\$(id -u)
systemctl --user restart $ARBITER_SERVICE || echo 'WARN: arbiter systemctl --user restart failed — may need an interactive login or loginctl enable-linger; check the :$ARBITER_PORT probe below'
echo '== [3/3] verify =='
echo -n 'HEAD: '; git -c safe.directory=$VM_ROOT rev-parse --short HEAD
# Health window: :7999 lupin-rest is a SLOW boot (config + postgres + snapshot manager +
# commons ~50-60s), so probe up to ~2min before calling it DOWN — a 30s window false-flagged a
# healthy deploy. :8001 arbiter answers on the first try. 18 tries x 8s = 144s ceiling.
for p in $APP_PORT $ARBITER_PORT; do
  st=DOWN
  for i in \$(seq 1 18); do
    st=\$(python3 -c \"import urllib.request,sys; sys.stdout.write(str(urllib.request.urlopen('http://127.0.0.1:'+'\$p'+'/health', timeout=5).status))\" 2>/dev/null) && break
    sleep 8
  done
  echo \":\$p health -> \$st (after ~\$((i*8))s)\"
done
echo '== test server overlay (only when its containers exist) =='
all_names=\"\$( sudo docker ps -a --format '{{.Names}}' )\" || all_names=\"\"
if grep -Fxq $TEST_REST_SERVICE <<< \"\$all_names\"; then
  # Recreate, never restart: the overlay's mounts and env resolve at container create, so a restart leaves a changed overlay
  # file unapplied (the node_modules volume never landed this way, 2026-11-11). --no-deps keeps the database container up.
  sudo docker compose -f $COMPOSE_FILE -f $TEST_COMPOSE_FILE --env-file $ENV_FILE up -d --force-recreate --no-deps $TEST_REST_SERVICE
  for i in \$(seq 1 90); do
    if python3 -c \"import urllib.request; urllib.request.urlopen('http://localhost:$TEST_PORT/health', timeout=2)\" 2>/dev/null; then echo \"$TEST_REST_SERVICE healthy after \$i poll(s)\"; break; fi
    sleep 2
  done
  # Row 114e469a: put the companion accounts back on every deploy, so a rebuilt test database is never left without them.
  ( $TEST_SEED_PIPE ) || echo 'WARN: the companion copy into lupin_db_test failed (above); the post arm below checks the tester login'
else
  echo 'overlay $TEST_REST_SERVICE is not on this VM; skipped'
fi
echo '== switch flips made on this server panel =='
sudo docker exec -w /var/lupin -e PYTHONPATH=/var/lupin/src $REST_CONTAINER python -m cosa.rest.cron_job_switches reapply || echo 'WARN: the recorded switch flips were not re-applied (above), so the panel shows the deployed values'
echo '== settings block the host cron jobs read =='
bash src/scripts/lib/set-host-config-block.sh $COMPOSE_FILE || echo 'WARN: the host settings block was not written (above), so cron jobs keep reading the Development switches'
echo '== install git hooks (pre-commit, pre-push) =='
bash src/scripts/install-git-hooks.sh || echo 'WARN: git hook install reported a problem (above); the post-deploy preflight below will say which hook is missing'
echo '== host tool venv: claude-agent-sdk at the pin =='
bash src/scripts/lib/sync-host-sdk-pin.sh pyproject.toml || echo 'WARN: the tool venv was not brought to the SDK pin (above); the post-deploy preflight below says what it holds'
echo '== host Node packages: npm ci =='
bash src/scripts/lib/sync-host-node-modules.sh $VM_ROOT || echo 'WARN: node_modules was not filled (above), so the duplicate check cannot run until it is'
echo '== [4/4] POST-deploy preflight (--phase post) =='
bash src/scripts/preflight-vm.sh --phase post || echo 'POST-deploy preflight reported BLOCKING failures (above). NOT rolling back — a rollback on a half-applied deploy is more dangerous than a named failure. Fix forward.'"
        if [ "$DRY_RUN" -eq 1 ]; then
            if [ "$RESTART_NOT_BEFORE" -gt 0 ]; then log "(dry-run) would hold the restart until epoch second $RESTART_NOT_BEFORE"; fi
            log "(dry-run) restart+verify on VM:"
            printf '%s\n' "$RESTART_CMD" >&2
        else
            wait_for_epoch "$RESTART_NOT_BEFORE"
            log "restarting :$APP_PORT rest + :$ARBITER_PORT arbiter, then verifying"
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                --command "$RESTART_CMD"
        fi
        # POST-deploy dev-side IAP firewall check (read-only). It reports and never rolls back, like the VM-side post preflight.
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) POST-deploy IAP firewall check: lupin-vm.sh firewall check"
        elif [ "${LUPIN_SKIP_PREFLIGHT:-0}" != "1" ]; then
            log "POST-deploy IAP firewall check"
            bash "${BASH_SOURCE[0]}" firewall check \
                || log "POST-deploy IAP firewall check reported a blocking port with no rule (above). Nothing was rolled back. Run the remedy line."
        fi
        # A required step that failed did not stop the deploy, so the servers were restarted; it fails the deploy here.
        if [ "${#DEPLOY_FAILURES[@]}" -gt 0 ]; then
            log "DEPLOY FINISHED WITH FAILURES: ${DEPLOY_FAILURES[*]}; the servers were restarted, nothing was rolled back"
            exit "$DEPLOY_EXIT_STEP_FAILED"
        fi
        ;;

    push-unversioned)
        # Ship the payloads GIT CANNOT DELIVER, driven by src/conf/vm-unversioned-manifest.tsv.
        # This category (gitignored secrets, personal data, VM-local config) used to live in
        # somebody's head and a fresh VM rediscovered each member BY FAILING — three times in
        # one day on 2026-07-25, one of which made EVERY transcription 500. The list is data
        # so that adding a payload is a row, not a code edit.
        require_project
        MANIFEST_FILE="$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." && pwd )/src/conf/vm-unversioned-manifest.tsv"
        [ -r "$MANIFEST_FILE" ] || die "manifest not readable: $MANIFEST_FILE"
        DEV_ROOT="$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." && pwd )"
        shipped=0; skipped_rows=0
        while IFS=$'\t' read -r m_local m_remote m_owner m_mode m_req; do
            case "$m_local" in ''|'#'*) continue ;; esac
            # local_path '-' means "VM-local, do NOT copy from dev" (e.g. cloud-gpu.env holds
            # VM-correct values a copy would clobber). Preflight still ASSERTS its presence.
            if [ "$m_local" = "-" ]; then
                log "skip (VM-local, assert-only): $m_remote"
                skipped_rows=$(( skipped_rows + 1 )); continue
            fi
            src_path="$m_local"
            case "$src_path" in /*) ;; *) src_path="$DEV_ROOT/$m_local" ;; esac
            if [ ! -e "${src_path%/}" ]; then
                log "WARN: local payload missing, cannot ship: $src_path"
                continue
            fi
            log "shipping $src_path -> $m_remote"
            if [ "$DRY_RUN" -eq 1 ]; then
                log "(dry-run) would push-file $src_path $m_remote (owner=$m_owner mode=$m_mode)"
            else
                case "$m_local" in
                    */) # directory: tar over the wire, then unpack with owner/mode applied
                        tarball="$( mktemp -t lupin-unversioned-XXXXXX.tgz )"
                        tar -czf "$tarball" -C "$( dirname "${src_path%/}" )" "$( basename "${src_path%/}" )"
                        gcloud compute scp "$tarball" "$VM_NAME:/tmp/lupin-unversioned.tgz" \
                            --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap
                        rm -f "$tarball"
                        gcloud compute ssh "$VM_NAME" --zone="$VM_ZONE" \
                            --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap $SSH_KEEPALIVE \
                            --command "sudo mkdir -p $( dirname "${m_remote%/}" ) && sudo tar -xzf /tmp/lupin-unversioned.tgz -C $( dirname "${m_remote%/}" ) && rm -f /tmp/lupin-unversioned.tgz && [ '$m_owner' = '-' ] || sudo chown -R $m_owner ${m_remote%/}"
                        ;;
                    *)  "$0" push-file "$src_path" "$m_remote"
                        [ "$m_mode" = "-" ] || gcloud compute ssh "$VM_NAME" --zone="$VM_ZONE" \
                            --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap $SSH_KEEPALIVE \
                            --command "sudo chmod $m_mode $m_remote && [ '$m_owner' = '-' ] || sudo chown $m_owner $m_remote"
                        ;;
                esac
            fi
            shipped=$(( shipped + 1 ))
        done < <( grep -v '^[[:space:]]*#' "$MANIFEST_FILE" | grep -v '^[[:space:]]*$' )
        log "push-unversioned done: $shipped shipped, $skipped_rows VM-local (assert-only)"

        # ── APPLY the Claude permission stanza we just shipped ──────────────────────
        # Shipping claude-permissions.json is only half the job: it is a SOURCE file, not a
        # live settings file. Nothing reads it until the merge runs, so a ship-without-apply
        # looks green in the manifest and changes nothing in behaviour. Merging here keeps
        # the two halves in one verb rather than in an operator's memory.
        # The merge is idempotent and touches ONLY the permissions block — the VM's own
        # hooks / env / model keys survive, which a whole-file copy would not.
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would apply the Claude permission stanza on $VM_NAME"
        else
            log "applying the Claude permission stanza on $VM_NAME"
            gcloud compute ssh "$VM_NAME" --zone="$VM_ZONE" \
                --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap $SSH_KEEPALIVE \
                --command "python3 $VM_ROOT/src/scripts/apply_claude_permissions.py --source $VM_DEEPILY_DATA_DIR/claude-permissions.json" \
                || log "WARN: permission merge did not complete — the VM may still prompt. Re-run: lupin-vm.sh run \"python3 $VM_ROOT/src/scripts/apply_claude_permissions.py\""
            log "NOTE: Claude Code loads settings at STARTUP — restart any live VM session to pick this up."
        fi

        log "verify with: lupin-vm.sh run \"cd $VM_ROOT && bash src/scripts/preflight-vm.sh --phase pre\""
        ;;

    creds-status)
        # R2 — print every authority for the notification API key SIDE BY SIDE.
        #
        # WHY: "the notification API key" is FIVE surfaces over TWO independent
        # validators, and BOTH of 2026-07-25's outages were the same defect at a
        # different validator — STT 401 (Secret Manager version eight months
        # stale) and DM missing_auth_header (the key file held the DEV BOX's key,
        # unregistered in the VM's database). Each surface looked fine on its own.
        # Nothing compared them, so nobody could see that they disagreed.
        #
        # THE ASYMMETRY THAT SHAPES THIS VERB: four surfaces hold a VALUE and can
        # be fingerprinted and compared. The fifth — the bcrypt row in the
        # server's api_keys table — is a one-way hash and can NEVER be compared,
        # only EXERCISED. That is why the acceptance probe is the design and not
        # a shortcut: for that validator, a request is the only question you can
        # ask. Fingerprints alone would leave the one surface that actually
        # rejects you unmeasured.
        require_project
        DEV_ROOT="$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." && pwd )"
        PFV_LIB="$DEV_ROOT/src/scripts/lib/preflight-vm-lib.sh"
        [ -r "$PFV_LIB" ] || die "preflight lib not readable: $PFV_LIB"
        # shellcheck source=lib/preflight-vm-lib.sh
        source "$PFV_LIB"

        CS_TARGET="${2:-local}"           # which ~/.lupin/config section to read
        CS_KEYFILE="$DEV_ROOT/src/conf/keys/notification-api-claude-code-dev"
        CS_SECRET_NAME="${LUPIN_NOTIFICATION_KEY_SECRET:-lupin-notification-api-key}"

        printf '\n%s\n' "== notification API key — every authority, side by side =="
        printf '%s\n\n' "   (fingerprints are sha256 prefixes; values are NEVER printed)"

        # ── surface 1: the in-repo key file ──────────────────────────────────
        # `set -e` is ON in this script. A bare `var=$(cmd)` ABORTS when cmd
        # returns non-zero — which here is ABSENT/UNREADABLE/EMPTY, i.e. every
        # state this verb exists to report. `|| rc=$?` keeps the branch alive.
        cs_rc=0; cs_file_val="$( pfv_read_secret_file "$CS_KEYFILE" )" || cs_rc=$?
        if [ $cs_rc -eq 0 ]; then cs_fp_file="$( pfv_secret_fingerprint "$cs_file_val" )"
        else cs_fp_file="$cs_file_val"; fi
        printf '  %-34s %s\n' "key file" "$cs_fp_file"
        [ $cs_rc -eq 2 ] && printf '  %-34s %s\n' "" "^ mode/uid — this was the 2026-07-25 defect; try: sudo cat"

        # ── surface 2: the LUPIN_API_KEY env var ─────────────────────────────
        if [ -n "${LUPIN_API_KEY:-}" ]; then cs_fp_env="$( pfv_secret_fingerprint "$LUPIN_API_KEY" )"
        else cs_fp_env="UNSET"; fi
        printf '  %-34s %s\n' "LUPIN_API_KEY env" "$cs_fp_env"

        # ── surface 3: whatever ~/.lupin/config's api_key_file points at ─────
        cs_cfg_path="$( awk -v sect="[$CS_TARGET]" '
            $0 == sect { inside = 1; next }
            /^\[/      { inside = 0 }
            inside && $1 == "api_key_file" { print $3; exit }
        ' "$HOME/.lupin/config" 2>/dev/null )"
        if [ -n "$cs_cfg_path" ]; then
            cs_cfg_path="${cs_cfg_path/#\~/$HOME}"
            cs_rc=0; cs_cfg_val="$( pfv_read_secret_file "$cs_cfg_path" )" || cs_rc=$?
            if [ $cs_rc -eq 0 ]; then cs_fp_cfg="$( pfv_secret_fingerprint "$cs_cfg_val" )"
            else cs_fp_cfg="$cs_cfg_val"; fi
        else
            cs_fp_cfg="NO-api_key_file-IN-[$CS_TARGET]"
        fi
        printf '  %-34s %s\n' "~/.lupin/config [$CS_TARGET]" "$cs_fp_cfg"
        [ -n "$cs_cfg_path" ] && printf '  %-34s -> %s\n' "" "$cs_cfg_path"

        # ── surface 4: Secret Manager ────────────────────────────────────────
        # UNAVAILABLE is reported as its own state. A tool that silently omitted
        # this row when gcloud is absent would let a stale Secret Manager version
        # — one of the two 07-25 outages — sit unexamined behind a clean report.
        if command -v gcloud >/dev/null 2>&1; then
            cs_sm_val="$( gcloud secrets versions access latest --secret="$CS_SECRET_NAME" \
                          --project="$LUPIN_GCP_PROJECT_ID" 2>/dev/null | tr -d '\n\r' )"
            if [ -n "$cs_sm_val" ]; then cs_fp_sm="$( pfv_secret_fingerprint "$cs_sm_val" )"
            else cs_fp_sm="ABSENT-OR-DENIED"; fi
        else
            cs_fp_sm="UNAVAILABLE (no gcloud on this host)"
        fi
        printf '  %-34s %s\n' "Secret Manager/$CS_SECRET_NAME" "$cs_fp_sm"

        # ── the comparison ───────────────────────────────────────────────────
        printf '\n'
        cs_rc=0
        pfv_fingerprints_agree "$cs_fp_file" "$cs_fp_env" "$cs_fp_cfg" "$cs_fp_sm" || cs_rc=$?
        # Count coverage and name the gaps. "AGREES" over two surfaces reads
        # exactly like "AGREES" over four unless the denominator is printed —
        # and with the key file ABSENT the agreeing pair may not include the
        # surface the caller actually uses.
        cs_ncomp=0; cs_gaps=""
        for cs_pair in "key-file:$cs_fp_file" "env:$cs_fp_env" "config:$cs_fp_cfg" "secret-manager:$cs_fp_sm"; do
            case "${cs_pair#*:}" in
                sha256:*) cs_ncomp=$(( cs_ncomp + 1 )) ;;
                *)        cs_gaps="$cs_gaps ${cs_pair%%:*}" ;;
            esac
        done
        [ -n "$cs_gaps" ] && printf '  COVERAGE: %s of 4 surfaces yielded a value; NOT compared:%s\n' "$cs_ncomp" "$cs_gaps"

        case $cs_rc in
            0) printf '  VERDICT: the %s comparable surface(s) AGREE\n' "$cs_ncomp" ;;
            1) printf '  VERDICT: ⚠️  SURFACES DISAGREE — at least two hold different keys\n'
               printf '           Both 2026-07-25 outages were exactly this, at different validators.\n' ;;
            2) printf '  VERDICT: NOT COMPARABLE — fewer than two surfaces yielded a value.\n'
               printf '           This is NOT agreement. One surface cannot corroborate itself.\n' ;;
        esac

        # ── surface 5: the DB bcrypt row — EXERCISE, with a control ──────────
        # A 200 alone does not prove the key was checked. Only a 401 on a
        # deliberately-wrong key proves the endpoint enforces the header at all;
        # without that arm, an endpoint that ignores X-API-Key reports success
        # for any key, including a wrong one.
        printf '\n%s\n' "== the fifth surface: the api_keys bcrypt row (exercise only) =="
        CS_URL="${LUPIN_CREDS_STATUS_URL:-http://localhost:$APP_PORT}"
        if [ "$cs_fp_file" != "${cs_fp_file#sha256:}" ]; then
            cs_good="$( curl -s -o /dev/null -w '%{http_code}' --max-time 20 -H "X-API-Key: $cs_file_val" "$CS_URL/api/dm/list" 2>/dev/null )"
            cs_bad="$(  curl -s -o /dev/null -w '%{http_code}' --max-time 20 -H "X-API-Key: creds-status-deliberately-invalid" "$CS_URL/api/dm/list" 2>/dev/null )"
            printf '  %-34s good=%s  wrong-key control=%s\n' "$CS_URL" "$cs_good" "$cs_bad"
            if   [ "$cs_good" = "200" ] && [ "$cs_bad" = "401" ]; then
                printf '  VERDICT: key ACCEPTED, and the control proves the header is enforced\n'
            elif [ "$cs_good" = "200" ] && [ "$cs_bad" = "200" ]; then
                printf '  VERDICT: ⚠️  PROBE IS VACUOUS — the wrong key also returned 200.\n'
                printf '           This endpoint is not checking the header; the 200 above means nothing.\n'
            elif [ "$cs_good" = "401" ]; then
                printf '  VERDICT: ⚠️  key REJECTED — readable, but NOT registered in THIS database.\n'
                printf '           Mint one against this deployment; a key from another is never valid here.\n'
            else
                printf '  VERDICT: inconclusive (good=%s bad=%s) — is the app up at %s?\n' "$cs_good" "$cs_bad" "$CS_URL"
            fi
        else
            printf '  SKIPPED: no readable key file to probe with (%s)\n' "$cs_fp_file"
        fi
        printf '\n'
        ;;

    preflight)
        # Standalone preflight. PHASE defaults to full; pass pre|post|full.
        #
        # BOTH SPELLINGS ACCEPTED (row c8f60c22). This verb took a bare POSITIONAL
        # while the script it wraps takes `--phase <val>`, so the obvious
        # `lupin-vm.sh preflight --phase pre` forwarded `--phase --phase` and the
        # inner script aborted. It aborted LOUDLY — the design working — but the
        # failure named the INNER script's argument handling for a mistake made at
        # the OUTER verb, which sends the reader to the wrong file. Two interfaces
        # for one concept, with nothing reconciling them.
        #
        # The whitelist below is also what keeps this safe to interpolate: PF_PHASE
        # is pasted into the remote `--command` string, so an unvalidated value is
        # an injection point as well as a typo.
        require_project
        PF_PHASE="${1:-full}"
        [ "$PF_PHASE" = "--phase" ] && PF_PHASE="${2:-}"      # accept the inner script's own spelling
        case "$PF_PHASE" in
            pre|post|full) ;;
            "") die "preflight: --phase given with no value. Usage: lupin-vm.sh preflight [pre|post|full]" ;;
            *)  die "preflight: unknown phase '$PF_PHASE'. Expected one of: pre, post, full (or --phase <one of those>)." ;;
        esac
        # The dev-side IAP firewall check runs first and is read-only. It cannot run on the VM, which has no gcloud
        # credentials. A blocking miss is remembered and the exit code is raised after the VM-side check has run.
        PF_FW_RC=0
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) dev-side IAP firewall check: lupin-vm.sh firewall check"
        else
            bash "${BASH_SOURCE[0]}" firewall check || PF_FW_RC=1
        fi
        runit gcloud compute ssh "$VM_NAME" \
            --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
            $SSH_KEEPALIVE \
            --command "cd $VM_ROOT && bash src/scripts/preflight-vm.sh --phase $PF_PHASE" || PF_FW_RC=1
        [ "$PF_FW_RC" -eq 0 ] || exit 1
        ;;

    install-hooks)
        # Link the two git hooks (pre-commit, pre-push) on the VM's checkout. `deploy` runs the
        # same installer after its checkout, so this verb is for a VM you did not just deploy to.
        # Safe to re-run: a correct link is left alone. See src/scripts/install-git-hooks.sh.
        require_project
        runit gcloud compute ssh "$VM_NAME" \
            --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
            $SSH_KEEPALIVE \
            --command "cd $VM_ROOT && bash src/scripts/install-git-hooks.sh"
        ;;

    install-cli)
        # Install Claude Code + the Claude Agent SDK on the VM's HOST command line (NOT inside the
        # app container — the image has them, but that's unreachable for interactive host use).
        # Uses uv (astral) to install Python 3.13 — the SAME python-build-standalone lineage the
        # Docker image bakes (docker/lupin/Dockerfile:281) — so the VM host is COMMENSURATE with the
        # dev box + image (both 3.13), not the VM's system 3.10. uv also sidesteps the base image's
        # missing python3-venv/ensurepip. The SDK venv lands on 3.13; its bundled `claude` binary is
        # symlinked onto PATH (mirrors Dockerfile:337-341). One install → Agent SDK + interactive
        # `claude`. Idempotent. OAuth is a one-time INTERACTIVE step you run yourself: `claude`.
        require_project
        RCMD_INSTALL="set -e
mkdir -p ~/.local/bin ~/.venvs
echo '== install uv (astral) =='
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH=\"\$HOME/.local/bin:\$PATH\"
echo -n 'uv '; uv --version
echo '== install Python 3.13 via uv (python-build-standalone — matches the image) =='
uv python install 3.13
echo '== create the Claude Agent SDK venv on 3.13 =='
uv venv --clear --python 3.13 ~/.venvs/claude-agent-sdk
echo '== install claude-agent-sdk into the venv =='
uv pip install --python ~/.venvs/claude-agent-sdk/bin/python -q claude-agent-sdk
echo '== symlink bundled claude -> ~/.local/bin/claude =='
CLAUDE_BIN=\$(~/.venvs/claude-agent-sdk/bin/python -c 'import claude_agent_sdk as m, pathlib as p; print(p.Path(m.__file__).parent / \"_bundled\" / \"claude\")')
ln -sf \"\$CLAUDE_BIN\" ~/.local/bin/claude
echo '== ensure ~/.local/bin on PATH (append to ~/.bashrc if missing) =='
grep -qxF 'export PATH=\"\$HOME/.local/bin:\$PATH\"' ~/.bashrc || echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.bashrc
echo '== versions =='
echo -n 'python '; ~/.venvs/claude-agent-sdk/bin/python --version
~/.local/bin/claude --version || echo '(claude installed; run it once interactively to OAuth login)'
~/.venvs/claude-agent-sdk/bin/python -c 'import claude_agent_sdk as m; print(\"claude-agent-sdk\", getattr(m, \"__version__\", \"?\"))'
echo 'NEXT (manual, interactive): open a fresh shell, run  claude  once, complete the OAuth login.'"
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) install Claude Code + Agent SDK on VM:"
            printf '%s\n' "$RCMD_INSTALL" >&2
        else
            log "installing Claude Code + Agent SDK on $VM_NAME host"
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                --command "$RCMD_INSTALL"
        fi
        ;;

    install-voice)
        # Register the cosa-voice MCP server in the VM user's Claude Code config by running the
        # repo's own installer there (row c9252819). The registration is per user and per host,
        # so a bundle push does not deliver it. The installer removes and re-adds the entry, so
        # the settings block must be passed through or a re-run resets it to the default.
        require_project
        VOICE_CHECKOUT="$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." && pwd )"
        if [ -n "${LUPIN_MCP_CONFIG_BLOCK:-}" ]; then
            VOICE_BLOCK="$LUPIN_MCP_CONFIG_BLOCK"
            VOICE_BLOCK_FROM="LUPIN_MCP_CONFIG_BLOCK"
        else
            # Row 0b043102. With no block named, the installer registered Lupin:+Development while
            # the VM's :7999 container read Lupin:+Testing-GCS, so the host spawn gate enforced the
            # wrong fleet cap and skeleton setting. Take the block from the compose file the VM runs,
            # so the two cannot drift. Exactly one config_block_id in that file, or refuse.
            VOICE_COMPOSE="$VOICE_CHECKOUT/$COMPOSE_FILE"
            [ -r "$VOICE_COMPOSE" ] || die "cannot read $VOICE_COMPOSE to find the :7999 settings block; set LUPIN_MCP_CONFIG_BLOCK"
            VOICE_BLOCK_LINES="$( grep -o 'config_block_id=[^" ]*' "$VOICE_COMPOSE" || true )"
            [ "$( printf '%s' "$VOICE_BLOCK_LINES" | grep -c . )" -eq 1 ] \
                || die "$VOICE_COMPOSE must name exactly one config_block_id (found: ${VOICE_BLOCK_LINES:-none}); set LUPIN_MCP_CONFIG_BLOCK"
            VOICE_BLOCK="${VOICE_BLOCK_LINES#config_block_id=}"
            VOICE_BLOCK_FROM="$COMPOSE_FILE"
        fi
        case "$VOICE_BLOCK" in
            ""|*[!A-Za-z0-9:+_-]*) die "$VOICE_BLOCK_FROM may hold only letters, digits and : + _ - (got '$VOICE_BLOCK')" ;;
        esac
        # A misspelled block passes the character check and would be registered as typed.
        # This checkout's settings file is the one the bundle ships, so ask it first.
        VOICE_LOCAL_INI="$VOICE_CHECKOUT/src/conf/lupin-app.ini"
        # The same header match the preflight uses on the VM, so the two cannot disagree.
        PFV_HEADER="[${VOICE_BLOCK//+/ }]" awk '
            { sub( /[ \t\r]+$/, "" ); if ( $0 == ENVIRON[ "PFV_HEADER" ] ) found = 1 }
            END { exit !found }' "$VOICE_LOCAL_INI" \
            || die "$VOICE_BLOCK_FROM names no block in $VOICE_LOCAL_INI: [${VOICE_BLOCK//+/ }]"
        log "settings block for the host cosa-voice entry: $VOICE_BLOCK (from $VOICE_BLOCK_FROM)"
        # After the installer, the entry is read back with the preflight's own reader and each
        # value is checked to resolve: the installer hides the CLI's stderr and its own verify
        # step is a notification, not a readback. A failed read says why before it stops; a
        # bare non-zero exit after the installer's "complete" banner explains nothing.
        # The hooks are read back too, with the same check as preflight D8 (pfv_cc_hooks_status, row
        # 264a6318): a refused hook merge is only a warning inside the installer, and it left the VM
        # without the context-tick installer hook.
        # LUPIN_INSTALL_FORCE_HOOKS=1 on the dev box is passed to the VM (row 264a6318): the hook merge
        # refuses a live entry that groups template hooks differently, which is how the VM kept stale hooks.
        VOICE_FORCE=""
        case "${LUPIN_INSTALL_FORCE_HOOKS:-0}" in
            0) ;;
            1) VOICE_FORCE="export LUPIN_INSTALL_FORCE_HOOKS=1
" ;;
            *) die "LUPIN_INSTALL_FORCE_HOOKS must be 0 or 1 (got '$LUPIN_INSTALL_FORCE_HOOKS')" ;;
        esac
        RCMD_VOICE="set -e
export PATH=\"\$HOME/.local/bin:\$PATH\"
export LUPIN_ROOT=$VM_ROOT
export LUPIN_CC_VENV=\"\$HOME/.venv-lupin-mcp\"
${VOICE_FORCE}bash $VM_ROOT/src/scripts/install-cosa-voice.sh --config-block=$VOICE_BLOCK
. $VM_ROOT/src/scripts/lib/preflight-vm-lib.sh
registered=\"\$( pfv_mcp_registration_env \"\$HOME/.claude.json\" cosa-voice LUPIN_CONFIG_MGR_CLI_ARGS )\" || { rc=\$?; echo \"READBACK FAILED (reader rc=\$rc; 1 = these scopes lack the variable, 2 = not registered, 3 = wrong shape, 4 = unreadable): \$registered\" >&2; exit \$rc; }
echo \"registered LUPIN_CONFIG_MGR_CLI_ARGS, as scope then value:\"
echo \"\$registered\"
echo \"\$registered\" | while IFS=\$'\\t' read -r scope value; do
    why=\"\$( pfv_config_mgr_args_resolve \"\$value\" $VM_ROOT )\" || { echo \"READBACK FAILED: the \$scope registration does not resolve: \$why\" >&2; exit 1; }
done
hooks=\"\$( pfv_cc_hooks_status \"\$HOME/.claude/settings.json\" $VM_ROOT/src/conf/claude-code-hooks.json $VM_ROOT/src/scripts/lib )\" || { rc=\$?; echo \"HOOK READBACK FAILED (rc=\$rc; 1 = a hook type or template hook is missing, 2 = unreadable, 3 = unparseable, 4 = cannot compare): \$hooks\" >&2; echo \"  a refused hook merge leaves the old hooks: check settings.json holds no hook the template lacks, then re-run from the dev box with LUPIN_INSTALL_FORCE_HOOKS=1\" >&2; exit \$rc; }
echo \"hooks: every template hook command is in settings.json\""
        refuse_while_held install-voice
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) register cosa-voice on VM:"
            printf '%s\n' "$RCMD_VOICE" >&2
        else
            log "registering cosa-voice on $VM_NAME host"
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                --command "$RCMD_VOICE"
        fi
        ;;
    harness-run|harness-cleanup|harness-setup|harness-provision)
        # The verbs of the harness live in a library of their own. The arm trees leave it out, so a seat there cannot read it.
        HARNESS_VERBS="$( dirname "${BASH_SOURCE[0]}" )/lib/reuse-harness-vm.sh"
        [ -f "$HARNESS_VERBS" ] || die "$SUBCMD is not in this checkout: no $HARNESS_VERBS"
        . "$HARNESS_VERBS"
        ;;

    push-env)
        # Sync your dev-box shell environment to the VM host so both feel identical. SCPs your alias
        # file + the uppercase generator, REGENERATES the uppercase aliases ON the VM (from the just-
        # shipped .bash_aliases), and ensures the VM ~/.bashrc sources both. Re-run whenever you
        # change local aliases. Idempotent (whole-line grep guards, no duplicate source lines).
        require_project
        ALIASES="$HOME/.bash_aliases"
        UC_GEN="$HOME/.bash_aliases_to_uc.py"
        [ -f "$ALIASES" ] || die "no $ALIASES on the dev box"
        [ -f "$UC_GEN" ]  || die "no $UC_GEN on the dev box (the uppercase-alias generator)"
        refuse_while_held push-env
        # NOTE: LUPIN_API_KEY is NOT shipped by push-env. The notify() X-API-Key (ck_live_) is
        # validated per-DATABASE (hash in the server's api_keys table). The VM runs its own test DB,
        # so the dev-box key can never validate there — a VM key must be MINTED against the VM DB
        # (create_service_account_postgres.py with LUPIN_ENV=testing) and set by hand. Shipping the
        # dev key here would only clobber that manual VM key via bashrc ordering. That exclusion is
        # expressed in the CONTRACT (writer = "minted ON the target"), not as a special case here.

        # ── the export set is DERIVED from src/conf/env-contract.tsv (R3b) ──────────
        # WHICH vars push-env writes is the contract's fact, asserted once. WHAT VALUE
        # each takes on the VM is machine-specific and stays here — the contract is
        # deliberately values-free (a path is legitimately /mnt/DATA01/... on dev and
        # /mnt/lupin-data/... on the VM).
        #
        # The two sets are compared IN BOTH DIRECTIONS below, and either mismatch is
        # fatal. That comparison — not the generation — is the point of this change:
        # today the derived set and the map agree exactly, so a check of the form
        # "generated == what we already emit" would pass while proving nothing. What
        # earns its keep is the FUTURE divergence:
        #   contract row with no value   -> preflight would assert the var, tell the
        #                                   operator to "run push-env", and push-env
        #                                   would not write it. A remedy that cannot
        #                                   clear its own alarm.
        #   value with no contract row   -> push-env writes a var nothing declares, so
        #                                   preflight never checks it and its absence
        #                                   on a fresh VM is discovered by failing.
        DEV_ROOT="$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." && pwd )"
        CONTRACT_FILE="$DEV_ROOT/src/conf/env-contract.tsv"
        PFV_LIB="$DEV_ROOT/src/scripts/lib/preflight-vm-lib.sh"
        [ -r "$PFV_LIB" ]       || die "preflight lib not readable: $PFV_LIB"
        [ -r "$CONTRACT_FILE" ] || die "env contract not readable: $CONTRACT_FILE"
        # shellcheck source=lib/preflight-vm-lib.sh
        source "$PFV_LIB"

        # The owner's address comes from LUPIN_VM_DEV_EMAIL, never from a committed file (resolve_vm_dev_email).
        resolve_vm_dev_email push-env

        # VM-side VALUES, keyed by contract var name. Single-quoted entries stay
        # LITERAL all the way to the VM (\$HOME must expand THERE, not here).
        declare -A PUSH_ENV_VALUES=(
            [LUPIN_ROOT]="$VM_ROOT"
            [PLANNING_IS_PROMPTING_ROOT]="$VM_PIP_ROOT"
            [DEEPILY_PROJECTS_DIR]="$VM_DEEPILY_PROJECTS_DIR"
            [DEEPILY_DATA_DIR]="$VM_DEEPILY_DATA_DIR"
            [LUPIN_CC_VENV]='$HOME/.venv-lupin-mcp'
            [LUPIN_DEV_EMAIL]="$LUPIN_VM_DEV_EMAIL"
        )

        CONTRACT_NAMES="$( pfv_contract_push_env_names "$CONTRACT_FILE" )" \
            || die "could not read the push-env var set from $CONTRACT_FILE"
        [ -n "$CONTRACT_NAMES" ] \
            || die "env contract declares NO push-env vars — refusing to write an empty environment to the VM (check the surface/writer columns in $CONTRACT_FILE)"

        # Direction 1 — every contract-declared var must have a value here.
        EXPORT_BLOCK=""
        while IFS= read -r ev_name; do
            [ -n "$ev_name" ] || continue
            [ -n "${PUSH_ENV_VALUES[$ev_name]+set}" ] || die \
                "env-contract.tsv declares $ev_name as push-env-written, but lupin-vm.sh has no VM value for it. Add it to PUSH_ENV_VALUES in the push-env verb, or change that row's writer column in $CONTRACT_FILE."
            ev_line="export $ev_name=${PUSH_ENV_VALUES[$ev_name]}"
            # whole-line grep guard: idempotent, and a CHANGED value appends a new
            # line that wins by bashrc ordering (later export overrides earlier).
            EXPORT_BLOCK="${EXPORT_BLOCK}grep -qxF '$ev_line' ~/.bashrc || echo '$ev_line' >> ~/.bashrc
"
        done <<< "$CONTRACT_NAMES"

        # Direction 2 — no value may exist without a contract row declaring it.
        for ev_name in "${!PUSH_ENV_VALUES[@]}"; do
            grep -qxF "$ev_name" <<< "$CONTRACT_NAMES" || die \
                "lupin-vm.sh would export $ev_name, but no row in $CONTRACT_FILE declares it as push-env-written (surface HOST/BOTH + writer mentioning push-env). Add the contract row, or drop it from PUSH_ENV_VALUES."
        done

        log "push-env will write $( printf '%s\n' "$CONTRACT_NAMES" | grep -c . ) contract-declared vars: $( printf '%s' "$CONTRACT_NAMES" | tr '\n' ' ' )"

        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) scp $ALIASES + $UC_GEN -> $VM_NAME:~/ ; then on VM: python3 ~/.bash_aliases_to_uc.py; ensure ~/.bashrc sources .bash_aliases + .bash_aliases_uc"
            # Print the generated block. A dry-run that names the vars but hides the
            # VALUES cannot catch the failure this verb actually produces on a VM —
            # a right var carrying a dev-box path. \$HOME must appear UNEXPANDED here;
            # if it reads as /home/rruiz, it will be baked in on the VM too.
            log "(dry-run) would append these lines to the VM ~/.bashrc (if absent); the notify address shows as <LUPIN_VM_DEV_EMAIL>:"
            printf '%s' "${EXPORT_BLOCK//"$LUPIN_VM_DEV_EMAIL"/<LUPIN_VM_DEV_EMAIL>}" | sed 's/^/    /'
        else
            log "scp alias files -> $VM_NAME:~/"
            gcloud compute scp "$ALIASES" "$UC_GEN" "$VM_NAME:~/" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap
            RCMD_ENV="set -e
echo '== regenerate ~/.bash_aliases_uc on the VM (from the shipped .bash_aliases) =='
python3 ~/.bash_aliases_to_uc.py
echo '== ensure ~/.bashrc sources both alias files (whole-line, idempotent) =='
grep -qxF 'source ~/.bash_aliases'    ~/.bashrc || echo 'source ~/.bash_aliases'    >> ~/.bashrc
grep -qxF 'source ~/.bash_aliases_uc' ~/.bashrc || echo 'source ~/.bash_aliases_uc' >> ~/.bashrc
echo '== export contract-declared vars in ~/.bashrc (whole-line, idempotent; set derived from src/conf/env-contract.tsv) =='
$EXPORT_BLOCK
echo '== ensure ~/.lupin/config exists (lupin CLI: api_url + notification recipient) =='
[ -d ~/.lupin ] || mkdir -m 750 ~/.lupin
chmod g-w,o-rwx ~/.lupin
if [ ! -f ~/.lupin/config ]; then
  ( umask 027; cat > ~/.lupin/config <<'LUPINCFG'
[environments]
default = local

[local]
api_url = http://localhost:7999
global_notification_recipient = $LUPIN_VM_DEV_EMAIL
LUPINCFG
  )
  echo '   created ~/.lupin/config'
else
  echo '   ~/.lupin/config already present — left as-is'
fi
echo '== tighten ~/.lupin modes: directory at most 750, config and notification key at most 640 (never loosened) =='
for lf in ~/.lupin/config ~/.lupin/notification-api.key; do [ -e \"\$lf\" ] && chmod g-wx,o-rwx \"\$lf\"; done; true
echo '== done — open a fresh shell (or: source ~/.bashrc) to pick up aliases + roots =='"
            log "regenerating uc aliases + wiring ~/.bashrc on VM"
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                --command "$RCMD_ENV"
        fi
        ;;

    push-project-id)
        # Row d3550878. docker-compose.cloud-gpu.yml requires LUPIN_GCP_PROJECT_ID, and the VM runs compose
        # with --env-file, which drops the shell's environment. So the line must be in the VM's env file, or
        # `config`, `ps` and every svc verb abort. The value is a project id, not a secret, so it may ride in
        # the command string. It is checked here so the env file never gets a value it could misread.
        require_project
        case "$LUPIN_GCP_PROJECT_ID" in
            *[!a-z0-9-]*) die "LUPIN_GCP_PROJECT_ID has characters a project id cannot have; use lowercase letters, digits and -" ;;
        esac
        PP_ENV_PATH="$VM_ROOT/$ENV_FILE"
        read -r -d '' RCMD_PP <<PPEOF || true
set -e
f='$PP_ENV_PATH'
sudo test -f "\$f" || { echo "no \$f on the VM; create it first" >&2; exit 3; }
owner=\$(sudo stat -c '%u:%g' "\$f"); mode=\$(sudo stat -c '%a' "\$f")
new=\$(mktemp); cur=\$(mktemp)
trap 'rm -f "\$new" "\$cur"' EXIT
sudo cat "\$f" > "\$cur"
awk 'BEGIN { done = 0 }
    index(\$0, "LUPIN_GCP_PROJECT_ID=") == 1 { if (!done) { print "LUPIN_GCP_PROJECT_ID=$LUPIN_GCP_PROJECT_ID"; done = 1 } next }
    { print }
    END { if (!done) print "LUPIN_GCP_PROJECT_ID=$LUPIN_GCP_PROJECT_ID" }' "\$cur" > "\$new"
if sudo cmp -s "\$new" "\$f"; then echo "LUPIN_GCP_PROJECT_ID: unchanged"; exit 0; fi
sudo install -o "\${owner%:*}" -g "\${owner#*:}" -m "\$mode" "\$new" "\$f"
echo "LUPIN_GCP_PROJECT_ID: written"
PPEOF
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would set LUPIN_GCP_PROJECT_ID in $PP_ENV_PATH on $VM_NAME. The remote command:"
            printf '%s\n' "$RCMD_PP" | sed 's/^/    /'
        else
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                $SSH_KEEPALIVE --command "$RCMD_PP"
            log "done. The container reads the env file at create: recreate it to apply (lupin-vm.sh deploy, or svc up -d --force-recreate)."
        fi
        ;;

    push-dev-email)
        # Row 5f745612. docker-compose.cloud-gpu.yml requires LUPIN_DEV_EMAIL in lupin-rest-cloud-gpu, so the app can
        # find the operator's account (a podcast card answered 500 without it). The VM runs compose with --env-file,
        # which drops the shell's environment, so the line must be in the VM's env file. push-env's ~/.bashrc export
        # reaches seats on the VM, not the container. The address rides on ssh's stdin, as push-test-login's password
        # does, so it is in no command line, log or dry-run output.
        require_project
        resolve_vm_dev_email push-dev-email
        DE_ENV_PATH="$VM_ROOT/$ENV_FILE"
        read -r -d '' RCMD_DE <<DEEOF || true
set -e
f='$DE_ENV_PATH'
sudo test -f "\$f" || { echo "no \$f on the VM; create it first" >&2; exit 3; }
IFS= read -r addr
[ -n "\$addr" ] || { echo "no value arrived on stdin" >&2; exit 4; }
owner=\$(sudo stat -c '%u:%g' "\$f"); mode=\$(sudo stat -c '%a' "\$f")
new=\$(mktemp); cur=\$(mktemp)
trap 'rm -f "\$new" "\$cur"' EXIT
sudo cat "\$f" > "\$cur"
ADDR="\$addr" awk 'BEGIN { addr = ENVIRON["ADDR"]; done = 0 }
    index(\$0, "LUPIN_DEV_EMAIL=") == 1 { if (!done) { print "LUPIN_DEV_EMAIL=" addr; done = 1 } next }
    { print }
    END { if (!done) print "LUPIN_DEV_EMAIL=" addr }' "\$cur" > "\$new"
if sudo cmp -s "\$new" "\$f"; then echo "LUPIN_DEV_EMAIL: unchanged"; exit 0; fi
had=no; if sudo grep -q '^LUPIN_DEV_EMAIL=' "\$f"; then had=yes; fi
sudo install -o "\${owner%:*}" -g "\${owner#*:}" -m "\$mode" "\$new" "\$f"
if [ "\$had" = yes ]; then echo "LUPIN_DEV_EMAIL: replaced"; else echo "LUPIN_DEV_EMAIL: set"; fi
DEEOF
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would set LUPIN_DEV_EMAIL in $DE_ENV_PATH on $VM_NAME, the address sent on stdin over IAP ssh. The remote command, which holds no address:"
            printf '%s\n' "$RCMD_DE" | sed 's/^/    /'
        else
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                $SSH_KEEPALIVE --command "$RCMD_DE" <<< "$LUPIN_VM_DEV_EMAIL"
            log "done. The container reads the env file at create: recreate it to apply (lupin-vm.sh deploy, or svc up -d --force-recreate)."
        fi
        ;;

    push-test-login)
        # Row 80513825. The VM's env file is VM-local and hand-written (see vm-unversioned-manifest.tsv), so
        # push-env, which writes ~/.bashrc exports, is the wrong door. The value rides on ssh's stdin; the
        # command string below holds no secret, so it is safe to log and to show in a process list.
        require_project
        TL_SECRET="lupin-db-test-password"
        TL_ENV_PATH="$VM_ROOT/$ENV_FILE"
        read -r -d '' RCMD_TL <<TLEOF || true
set -e
f='$TL_ENV_PATH'
sudo test -f "\$f" || { echo "no \$f on the VM; create it first" >&2; exit 3; }
IFS= read -r pw
[ -n "\$pw" ] || { echo "no value arrived on stdin" >&2; exit 4; }
owner=\$(sudo stat -c '%u:%g' "\$f"); mode=\$(sudo stat -c '%a' "\$f")
new=\$(mktemp); cur=\$(mktemp)
trap 'rm -f "\$new" "\$cur"' EXIT
sudo cat "\$f" > "\$cur"
PW="\$pw" awk 'BEGIN { pw = ENVIRON["PW"]; done = 0 }
    index(\$0, "LUPIN_TEST_DB_PASSWORD=") == 1 { if (!done) { print "LUPIN_TEST_DB_PASSWORD=" pw; done = 1 } next }
    { print }
    END { if (!done) print "LUPIN_TEST_DB_PASSWORD=" pw }' "\$cur" > "\$new"
if sudo cmp -s "\$new" "\$f"; then echo "LUPIN_TEST_DB_PASSWORD: unchanged"; exit 0; fi
had=no; if sudo grep -q '^LUPIN_TEST_DB_PASSWORD=' "\$f"; then had=yes; fi
sudo install -o "\${owner%:*}" -g "\${owner#*:}" -m "\$mode" "\$new" "\$f"
if [ "\$had" = yes ]; then echo "LUPIN_TEST_DB_PASSWORD: replaced"; else echo "LUPIN_TEST_DB_PASSWORD: set"; fi
TLEOF
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would read Secret Manager $TL_SECRET with your gcloud login, then send it on stdin over IAP ssh to $VM_NAME to set LUPIN_TEST_DB_PASSWORD in $TL_ENV_PATH. The remote command, which holds no secret:"
            printf '%s\n' "$RCMD_TL" | sed 's/^/    /'
        else
            tl_value="$( gcloud secrets versions access latest --secret="$TL_SECRET" --project="$LUPIN_GCP_PROJECT_ID" | tr -d '\r\n' )" \
                || die "could not read Secret Manager $TL_SECRET (needs your IAM access to it)"
            [ -n "$tl_value" ] || die "Secret Manager $TL_SECRET has no value; add one first"
            # An env file is read by compose, not a shell: refuse anything it could misread. The value is never printed.
            case "$tl_value" in
                *[!A-Za-z0-9._~@%+=/-]*) die "the value of $TL_SECRET has characters an env file may misread; use letters, digits and . _ ~ @ % + = / -" ;;
            esac
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                $SSH_KEEPALIVE --command "$RCMD_TL" <<< "$tl_value"
            unset tl_value
            log "done. The container reads the env file at create: recreate it to apply (lupin-vm.sh deploy, or svc up -d --force-recreate)."
        fi
        ;;

    push-test-mock-login)
        # Decision 2e2324dd. Cron never reads ~/.bashrc, so the daily vector refresh gets its login from an
        # owner-only file instead. The two values ride on stdin; the writer below holds no secret.
        require_project
        TM_WHERE="${1:-local}"
        case "$TM_WHERE" in local|vm) ;; *) die "push-test-mock-login takes local or vm, not '$TM_WHERE'" ;; esac
        TM_EMAIL_SECRET="lupin-test-mock-jobs-email"
        TM_PASSWORD_SECRET="lupin-test-mock-jobs-password"
        TM_REL=".lupin/reuse-vector-refresh.env"
        read -r -d '' RCMD_TM <<'TMEOF' || true
set -e
umask 077
d="$HOME/${rel%/*}"; f="$HOME/$rel"
IFS= read -r em
IFS= read -r pw
[ -n "$em" ] && [ -n "$pw" ] || { echo "no value arrived on stdin" >&2; exit 4; }
mkdir -p "$d"
new=$(mktemp "$d/.tmp-login.XXXXXX")
trap 'rm -f "$new"' EXIT
printf "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL='%s'\nLUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD='%s'\n" "$em" "$pw" > "$new"
chmod 600 "$new"
if cmp -s "$new" "$f" && [ "$(stat -c '%a' "$f")" = 600 ]; then echo "$f: unchanged"; exit 0; fi
had=no; [ -e "$f" ] && had=yes
mv -f "$new" "$f"
if [ "$had" = yes ]; then echo "$f: replaced"; else echo "$f: set"; fi
TMEOF
        RCMD_TM="rel='$TM_REL'
$RCMD_TM"
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would read Secret Manager $TM_EMAIL_SECRET and $TM_PASSWORD_SECRET with your gcloud login, then write ~/$TM_REL ($TM_WHERE, mode 600) with the values on stdin. The command, which holds no secret:"
            printf '%s\n' "$RCMD_TM" | sed 's/^/    /'
        else
            tm_email="$( gcloud secrets versions access latest --secret="$TM_EMAIL_SECRET" --project="$LUPIN_GCP_PROJECT_ID" | tr -d '\r\n' )" \
                || die "could not read Secret Manager $TM_EMAIL_SECRET (needs your IAM access to it)"
            tm_password="$( gcloud secrets versions access latest --secret="$TM_PASSWORD_SECRET" --project="$LUPIN_GCP_PROJECT_ID" | tr -d '\r\n' )" \
                || die "could not read Secret Manager $TM_PASSWORD_SECRET (needs your IAM access to it)"
            [ -n "$tm_email" ] || die "Secret Manager $TM_EMAIL_SECRET has no value; add one first"
            [ -n "$tm_password" ] || die "Secret Manager $TM_PASSWORD_SECRET has no value; add one first"
            # The file is sourced by a shell inside single quotes: refuse a quote, which would end the string. Neither value is printed.
            case "$tm_email$tm_password" in
                *\'*) die "a value of $TM_EMAIL_SECRET or $TM_PASSWORD_SECRET holds a single quote, which the env file cannot carry" ;;
            esac
            if [ "$TM_WHERE" = vm ]; then
                gcloud compute ssh "$VM_NAME" \
                    --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                    $SSH_KEEPALIVE --command "$RCMD_TM" <<< "$tm_email"$'\n'"$tm_password"
            else
                { printf '%s\n' "$tm_email"; printf '%s\n' "$tm_password"; } | bash -c "$RCMD_TM"
            fi
            unset tm_email tm_password
            log "done. Install the cron lines on that host with: src/scripts/lupin-vm.sh install-refresh-cron (a person runs it)."
        fi
        ;;

    push-jev-key)
        # Row a65a6de3 (P0, Rick 22 Nov 2026). start-cc-with-tmux.sh (cctmx) gives a seat the Jev key only when the
        # launching shell or the tmux global environment holds JEV_API_TOASTER. On the dev box it is an export in
        # ~/.bashrc; nothing ever put it on the VM, so every VM seat started without it and the reuse tools answered
        # KEY_UNREADABLE. The value comes from the caller's shell and rides on stdin; the writer below holds no secret.
        require_project
        JK_REL=".lupin/jev.env"
        JK_SOURCE_LINE='[ -r ~/.lupin/jev.env ] && . ~/.lupin/jev.env'   # PFV_JEV_SOURCE_LINE in preflight-vm-lib.sh checks this exact line
        read -r -d '' RCMD_JK <<'JKEOF' || true
set -e
umask 077
d="$HOME/${rel%/*}"; f="$HOME/$rel"
IFS= read -r key
[ -n "$key" ] || { echo "no value arrived on stdin" >&2; exit 4; }
mkdir -p "$d"
new=$(mktemp "$d/.tmp-jev.XXXXXX")
trap 'rm -f "$new"' EXIT
printf "export JEV_API_TOASTER='%s'\n" "$key" > "$new"
chmod 600 "$new"
state=unchanged
if ! { cmp -s "$new" "$f" && [ "$(stat -c '%a' "$f")" = 600 ]; }; then
    state=set; [ -e "$f" ] && state=replaced
    mv -f "$new" "$f"
fi
echo "$f: $state"
touch "$HOME/.bashrc"
if grep -qxF "$src_line" "$HOME/.bashrc"; then echo "~/.bashrc already sources it"
else
    [ -z "$(tail -c1 "$HOME/.bashrc")" ] || echo >> "$HOME/.bashrc"     # a last line with no newline would swallow ours
    printf '%s\n' "$src_line" >> "$HOME/.bashrc"; echo "~/.bashrc now sources it"
fi
JKEOF
        RCMD_JK="rel='$JK_REL'
src_line='$JK_SOURCE_LINE'
$RCMD_JK"
        jk_key="${JEV_API_TOASTER:-}"
        [ -n "$jk_key" ] || die "JEV_API_TOASTER is not set in this shell, so there is nothing to send. Run from an interactive shell that has it (~/.bashrc)."
        # The same character set start-cc-with-tmux.sh passes through tmux. Outside it, the VM's launcher would refuse the
        # key anyway, and a quote would end the string the env file wraps it in. The value is not printed.
        [[ "$jk_key" =~ ^[A-Za-z0-9._~+/=:-]+$ ]] || die "JEV_API_TOASTER holds characters the VM's launcher will not pass through tmux (value not shown); nothing was sent"
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would send JEV_API_TOASTER from this shell on stdin and write ~/$JK_REL on $VM_NAME (mode 600). The command, which holds no secret:"
            printf '%s\n' "$RCMD_JK" | sed 's/^/    /'
        else
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                $SSH_KEEPALIVE --command "$RCMD_JK" <<< "$jk_key"
            log "done. A new interactive shell on the VM has the key; cctmx started from it hands the key to the seat."
        fi
        unset jk_key
        ;;

    push-dist)
        # The VM bind-mounts its checkout's ./src over the image, so the bundles baked into the image are hidden and the
        # gitignored static/dist/ must be on the VM checkout itself. Ship the locally built folders by archive+SCP.
        #
        #   push-dist [commit]
        #     With a commit (deploy passes the one it bundled): build in a detached tree at that commit, so a
        #     landing in this checkout during the run changes neither the bytes nor the stamp. node_modules is
        #     borrowed from this checkout. Without one: ship what is built here, rebuilding what is stale.
        require_project
        PD_SHA="${1:-}"
        if [ -n "$PD_SHA" ]; then
            PD_MAIN="$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." && pwd )"
            PD_SHA="$( git -C "$PD_MAIN" rev-parse --verify --quiet "$PD_SHA^{commit}" )" \
                || die "push-dist: '$1' is not a commit in $PD_MAIN. Nothing was sent."
            if [ "$DRY_RUN" -eq 1 ]; then
                log "(dry-run) would build the bundles from $PD_SHA in a detached tree, then: tar -czf dist.tar.gz $DIST_BUNDLES .dist-stamp; gcloud compute scp -> VM:/tmp; sudo tar -xzf -C $VM_ROOT/src/lupin_app/static/dist; chown 1001"
                exit 0
            fi
            PD_TREE="$PD_MAIN/.claude/worktrees/promote-build-$$"
            mkdir -p "$( dirname "$PD_TREE" )"
            trap pd_remove_tree EXIT
            git -C "$PD_MAIN" worktree add --detach --quiet "$PD_TREE" "$PD_SHA" \
                || die "push-dist: could not check out $PD_SHA for the build. Nothing was sent."
            ln -s "$PD_MAIN/node_modules" "$PD_TREE/node_modules"
            PD_ROOT="$PD_TREE"
            PD_LOCAL="$PD_TREE/src/lupin_app/static/dist"
            pd_npm_build "$PD_ROOT" || die "push-dist: npm run build failed twice at $PD_SHA. Nothing was sent."
        else
            PD_LOCAL="$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." && pwd )/src/lupin_app/static/dist"
            PD_MISSING=""
            for PD_B in $DIST_BUNDLES; do
                [ -f "$PD_LOCAL/$PD_B/manifest.json" ] || PD_MISSING="$PD_MISSING $PD_B"
            done
            [ -z "$PD_MISSING" ] || die "push-dist: not built in $PD_LOCAL:$PD_MISSING (run: npm run build). Nothing was sent."
            # Say how fresh each bundle is beside the newest TypeScript source (a warning only, never a refusal: a file's
            # modified time says when it was saved, not whether the bundle matches it).
            PD_SRC_NEWEST="$( find "$PD_LOCAL/../js" -name '*.ts' -printf '%T@\n' 2>/dev/null | sort -n | tail -1 || true )"
            PD_SRC_TIME="$( [ -n "$PD_SRC_NEWEST" ] && date -u -d "@${PD_SRC_NEWEST%.*}" +%Y-%m-%dT%H:%M:%SZ || echo unknown )"
            for PD_B in $DIST_BUNDLES; do
                PD_BUILT="$( sed -n 's/.*"built"[^"]*"\([^"]*\)".*/\1/p' "$PD_LOCAL/$PD_B/manifest.json" )"
                PD_NOTE=""
                [ -n "$PD_BUILT" ] && [ "$PD_SRC_TIME" != unknown ] && [[ "$PD_BUILT" < "$PD_SRC_TIME" ]] && PD_NOTE="  WARN: older than the newest source; run npm run build"
                log "bundle $PD_B: built ${PD_BUILT:-unknown}, newest source $PD_SRC_TIME$PD_NOTE"
            done
            PD_ROOT="$( cd "$( dirname "$PD_LOCAL" )/../../.." && pwd )"
        fi
        # Judge the bundles by bytes, not by file times (row 8d67e474): check_bundle_freshness.py rebuilds into a temp
        # directory and compares. STALE (exit 1) -> npm run build, then the drivers still stale or missing. Anything but FRESH after that
        # refuses, because a stale bundle shipped to the VM serves old code over new source (measured 16 Nov 2026).
        PD_FRESH=( python3 "$PD_ROOT/src/scripts/check_bundle_freshness.py" --quiet )
        PD_RC=0; "${PD_FRESH[@]}" || PD_RC=$?
        # 1 is STALE. 2 is REFUSED, which a build repairs only when the check names a driver (a missing harness file).
        PD_WOULD=0      # a dry run that would have built something does not refuse
        if [ "$PD_RC" -eq 1 ] || [ "$PD_RC" -eq 2 ]; then
            if [ "$DRY_RUN" -eq 1 ]; then
                if [ "$PD_RC" -eq 1 ]; then
                    log "(dry-run) bundles are STALE; would run: npm run build, then judge them again"
                    PD_WOULD=1
                else
                    PD_DRIVERS="$( "${PD_FRESH[@]}" --stale-drivers || true )"
                    if [ -n "$PD_DRIVERS" ]; then
                        log "(dry-run) bundles are missing; would run: $( echo $PD_DRIVERS ), then judge them again"
                        PD_WOULD=1
                    fi
                fi
            else
                if [ "$PD_RC" -eq 1 ]; then
                    log "bundles are STALE against the source; running npm run build"
                    pd_npm_build "$PD_ROOT" || die "push-dist: npm run build failed twice. Nothing was sent."
                    PD_RC=0; "${PD_FRESH[@]}" || PD_RC=$?
                fi
                # `npm run build` does not run every driver the check judges (the harness drivers, for one), so
                # what is still STALE or missing is built by the drivers the check itself names, then judged once more.
                if [ "$PD_RC" -eq 1 ] || [ "$PD_RC" -eq 2 ]; then
                    for PD_DRIVER in $( "${PD_FRESH[@]}" --stale-drivers || true ); do
                        log "still not FRESH; running $PD_DRIVER"
                        bash "$PD_ROOT/$PD_DRIVER" || die "push-dist: $PD_DRIVER failed. Nothing was sent."
                    done
                    PD_RC=0; "${PD_FRESH[@]}" || PD_RC=$?
                fi
            fi
        fi
        if [ "$PD_WOULD" -eq 0 ]; then
            [ "$PD_RC" -eq 0 ] || die "push-dist: the bundles are not FRESH against the source (check_bundle_freshness.py exit $PD_RC). Nothing was sent."
        fi
        # The stamp says which commit the bundles were judged FRESH at; the VM preflight compares it to the VM's HEAD.
        PD_STAMP_SHA="$( git -C "$PD_ROOT" rev-parse HEAD 2>/dev/null || true )"
        PD_DEST="$VM_ROOT/src/lupin_app/static/dist"
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would: tar -czf dist.tar.gz $DIST_BUNDLES .dist-stamp; gcloud compute scp -> VM:/tmp; sudo mkdir -p $PD_DEST; sudo tar -xzf -C $PD_DEST; chown 1001"
        else
            PD_TAR="$( mktemp -t "lupin-dist-XXXXXX.tar.gz" )"
            # shellcheck disable=SC2086
            printf '%s\n' "$PD_STAMP_SHA" > "$PD_LOCAL/.dist-stamp"
            tar -czf "$PD_TAR" -C "$PD_LOCAL" $DIST_BUNDLES .dist-stamp || die "push-dist: tar failed"
            gcloud compute scp "$PD_TAR" "$VM_NAME:/tmp/lupin-dist.tar.gz" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap
            rm -f "$PD_TAR"
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                $SSH_KEEPALIVE \
                --command "sudo mkdir -p $PD_DEST && sudo tar -xzf /tmp/lupin-dist.tar.gz -C $PD_DEST && sudo chown -R 1001:1001 $PD_DEST && rm -f /tmp/lupin-dist.tar.gz && echo DIST_SHIPPED && ls $PD_DEST"
        fi
        ;;

    install-refresh-cron)
        # The one command that installs the reuse-vector refresh cron. Cron and a non-interactive ssh shell never read
        # ~/.bashrc, so the variables the job needs are set here, from known paths, not from the caller's shell.
        require_project
        IR_WHERE="${1:-local}"
        case "$IR_WHERE" in local|vm) ;; *) die "install-refresh-cron takes local or vm, not '$IR_WHERE'" ;; esac
        IR_PREP=""; IR_BACKUP=""
        if [ "$IR_WHERE" = vm ]; then
            IR_ROOT="$VM_ROOT"; IR_DATA="$VM_DEEPILY_DATA_DIR"; IR_PIP="$VM_PIP_ROOT"
            # The purpose-line hand-off folder sits inside the checkout, which the container user (uid 1001) owns, so
            # the ssh user that cron runs as cannot create it (Permission denied on the first build, 2026-10-25).
            # Create it owned by 1001 with this user's group, group-writable and setgid, so both sides can write.
            IR_PREP="HANDOFF=\"\$( sed -n 's/^reuse candidate purpose handoff subdir *= *//p' src/conf/lupin-app.ini | head -1 )\"
[ -n \"\$HANDOFF\" ] || { echo 'ERROR: src/conf/lupin-app.ini has no reuse candidate purpose handoff subdir'; exit 1; }
sudo install -d -m 2775 -o 1001 -g \"\$( id -g )\" \"$IR_ROOT/\$HANDOFF\""
            # cron_generate writes its crontab backup under the checkout, in folders the ssh user cannot create (Permission
            # denied on io/jobs, 2026-11-11). Ask cron_generate for the folder, so the path has one home, and create each level
            # below io the same way as the hand-off folder. No backup means no write, so this must exist first.
            IR_BACKUP="BDIR=\"\$( PYTHONPATH=\"\$LUPIN_ROOT/src\" \"\$CGPY\" -m lupin_mcp.cron_generate --backup-dir )\"
[ -n \"\$BDIR\" ] || { echo 'ERROR: cron_generate --backup-dir printed nothing'; exit 1; }
IFS=/ read -ra BPARTS <<< \"\$BDIR\"
BPATH=\"$IR_ROOT/\${BPARTS[0]}\"
for BPART in \"\${BPARTS[@]:1}\"; do BPATH=\"\$BPATH/\$BPART\"; sudo install -d -m 2775 -o 1001 -g \"\$( id -g )\" \"\$BPATH\"; done"
            # The vector build imports numpy late, and ~/.venv-lupin-mcp has none and no pip (cron runs died at
            # vector_build.py on 2026-10-29 and 10-30). The doc-lint judge's report imports scipy. Install the pinned
            # file with uv, else ensurepip plus pip, when either is missing.
            IR_PREP="$IR_PREP
VENVPY=\"\$HOME/.venv-lupin-mcp/bin/python\"
if [ -x \"\$VENVPY\" ] && ! \"\$VENVPY\" -c 'import numpy, scipy' 2>/dev/null; then
  NUMPY_REQ=\"$IR_ROOT/src/scripts/requirements-reuse-vector-refresh.txt\"
  if [ -x \"\$HOME/.local/bin/uv\" ]; then \"\$HOME/.local/bin/uv\" pip install --python \"\$VENVPY\" -r \"\$NUMPY_REQ\"
  else \"\$VENVPY\" -m ensurepip --upgrade && \"\$VENVPY\" -m pip install -r \"\$NUMPY_REQ\"; fi
fi"
        else
            IR_ROOT="$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." && pwd )"
            IR_DATA="${DEEPILY_DATA_DIR:-}"; IR_PIP="${PLANNING_IS_PROMPTING_ROOT:-}"
            [ -n "$IR_DATA" ] || die "install-refresh-cron local needs DEEPILY_DATA_DIR set, so the cron lines can carry it"
            [ -n "$IR_PIP" ] || die "install-refresh-cron local needs PLANNING_IS_PROMPTING_ROOT set, so the cron lines can carry it"
        fi
        RCMD_IR="set -e
export LUPIN_ROOT='$IR_ROOT' DEEPILY_DATA_DIR='$IR_DATA' PLANNING_IS_PROMPTING_ROOT='$IR_PIP'
# cron_generate builds a ConfigurationManager, which needs this variable; the job registry carries the value the cron jobs run with.
LUPIN_CONFIG_MGR_CLI_ARGS=\"\$( python3 -c \"import json; print( json.load( open( '$IR_ROOT/src/conf/job-registry.json' ) )[ 'defaults' ][ 'run_env' ][ 'LUPIN_CONFIG_MGR_CLI_ARGS' ] )\" )\"
[ -n \"\$LUPIN_CONFIG_MGR_CLI_ARGS\" ] || { echo 'ERROR: no LUPIN_CONFIG_MGR_CLI_ARGS in $IR_ROOT/src/conf/job-registry.json'; exit 1; }
export LUPIN_CONFIG_MGR_CLI_ARGS
[ -r \"\$HOME/.lupin/reuse-vector-refresh.env\" ] || echo \"WARN: \$HOME/.lupin/reuse-vector-refresh.env is missing, so the refresh cannot log in; run lupin-vm.sh push-test-mock-login $IR_WHERE\"
cd '$IR_ROOT'
$IR_PREP
# cron_generate writes the one job's lines (--only leaves every other crontab line alone). cron-job.sh picks the
# interpreter: the VM's checkout has a .venv that cannot import requests, so an executable check is not enough (2026-12-30).
CGPY=\"\$( src/scripts/cron-job.sh --which-python )\"
$IR_BACKUP
PYTHONPATH=\"\$LUPIN_ROOT/src\" \"\$CGPY\" -m lupin_mcp.cron_generate --only vector-refresh-lupin --install
bash src/scripts/reuse-vector-refresh.sh --status"
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would run on the $IR_WHERE host:"
            printf '%s\n' "$RCMD_IR" | sed 's/^/    /'
        elif [ "$IR_WHERE" = vm ]; then
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                $SSH_KEEPALIVE --command "$RCMD_IR"
        else
            bash -c "$RCMD_IR"
        fi
        ;;

    kernel-settings-check)
        # Row a863ee87. Exit 0 no fault, 1 a fault named, 3 not checked. Optional ref, default HEAD.
        [ "$#" -le 1 ] || die "kernel-settings-check takes at most one ref"
        vm_kernel_settings_check "${1:-HEAD}"
        ;;

    secrets-check)
        # Row c22e5ec1. Which Secret Manager secrets do this script's verbs read, and does each have an enabled
        # version? Detects and prints the line a person runs; it never writes a secret.
        require_project
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would ask Secret Manager, with your gcloud login, whether each of these has an enabled version:"
            vm_secret_names | sed 's/^/    /'
        else
            vm_secrets_check
        fi
        ;;

    push-test-server-secrets)
        # Row 8d67e474. The secret files the overlay mounts. Values ride on ssh stdin (four lines); the remote
        # command below holds no secret, so it is safe to log and to show in a process list.
        require_project
        TS_SECRETS="lupin-db-password lupin-db-test-password lupin-test-mock-jobs-email lupin-test-mock-jobs-password"
        read -r -d '' RCMD_TS <<'TSEOF' || true
set -e
umask 077
sudo test -f "$envfile" || { echo "no $envfile on the VM; create it first" >&2; exit 3; }
IFS= read -r app || true; IFS= read -r tst || true; IFS= read -r em || true; IFS= read -r pw || true
[ -n "$app" ] && [ -n "$tst" ] && [ -n "$em" ] && [ -n "$pw" ] || { echo "a value did not arrive on stdin" >&2; exit 4; }
gid="$(sudo sed -n 's/^LUPIN_BRIDGE_GID=//p' "$envfile" | tail -1)"
[ -n "$gid" ] || { echo "LUPIN_BRIDGE_GID is not in $envfile" >&2; exit 5; }
sudo install -d -m 0750 -o root -g "$gid" "$dir"
put() {
  new="$(mktemp)"; cat > "$new"
  if sudo test -f "$dir/$1" && sudo cmp -s "$new" "$dir/$1"; then echo "$1: unchanged"
  else sudo install -o root -g "$gid" -m 0440 "$new" "$dir/$1"; echo "$1: written"; fi
  rm -f "$new"
}
printf '%s\n' "$app" | put db_app_password
printf '%s\n' "$tst" | put db_test_password
printf "export LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL='%s'\nexport LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD='%s'\n" "$em" "$pw" | put test_env.sh
for n in db_admin_password db_host_password; do
  if sudo test -s "$dir/$n"; then echo "$n: kept"; else openssl rand -hex 24 | put "$n"; fi
done
TSEOF
        RCMD_TS="envfile='$VM_ROOT/$ENV_FILE'; dir='$TEST_SECRETS_DIR'
$RCMD_TS"
        if [ "$DRY_RUN" -eq 1 ]; then
            log "(dry-run) would read Secret Manager $TS_SECRETS with your gcloud login, then send the four values on stdin over IAP ssh to $VM_NAME. The remote command, which holds no secret:"
            printf '%s\n' "$RCMD_TS" | sed 's/^/    /'
        else
            ts_vals=""
            for ts_name in $TS_SECRETS; do
                ts_one="$( gcloud secrets versions access latest --secret="$ts_name" --project="$LUPIN_GCP_PROJECT_ID" | tr -d '\r\n' )" \
                    || die "could not read Secret Manager $ts_name (needs your IAM access to it)"
                [ -n "$ts_one" ] || die "Secret Manager $ts_name has no value; add one first"
                # The two role passwords go through psql's \set and a compose secret file: hex-safe characters only.
                # The tester login is written inside single quotes into a sourced file: no single quote.
                case "$ts_name" in
                    lupin-db-*) case "$ts_one" in *[!A-Za-z0-9._~@%+=/-]*) die "the value of $ts_name has characters a psql variable may misread; use letters, digits and . _ ~ @ % + = / -" ;; esac ;;
                    *) case "$ts_one" in *\'*) die "the value of $ts_name holds a single quote, which the sourced env file cannot carry" ;; esac ;;
                esac
                ts_vals="${ts_vals}${ts_one}"$'\n'
            done
            # ts_vals ends in a newline and a here-string adds one, so the last is dropped here: the bytes sent are unchanged.
            gcloud compute ssh "$VM_NAME" \
                --zone="$VM_ZONE" --project="$LUPIN_GCP_PROJECT_ID" --tunnel-through-iap \
                $SSH_KEEPALIVE --command "$RCMD_TS" <<< "${ts_vals%$'\n'}"
            unset ts_vals ts_one
            log "done. Next: test-server prep, then test-server up, then test-server roles --apply."
        fi
        ;;

    test-server)
        # Row 8d67e474. Everything here is a person's command; nothing starts by itself.
        action="${1:-}"
        case "$action" in
            prep)
                # The same one-time setup the flow-ratio folder needs: group-writable and setgid, so the container
                # (uid 1001 plus the host gid) and the host user both write. create_host_path is false in the overlay.
                remote_script "make $TEST_STATE_DIR/sessions-test and $TEST_STATE_DIR/flow-ratio (2775)" \
                    "set -e; for d in sessions-test flow-ratio; do mkdir -p '$TEST_STATE_DIR'/\$d; chmod 2775 '$TEST_STATE_DIR'/\$d; done; ls -ld '$TEST_STATE_DIR'/sessions-test '$TEST_STATE_DIR'/flow-ratio"
                ;;
            node-modules)
                # Row 8d67e474. The volume starts empty and root-owned, so the one-shot runs as root; --ignore-scripts
                # keeps install scripts from running, --no-deps leaves the database container alone, and the npm cache
                # goes to /tmp so nothing lands in the checkout. The last command is the proof: esbuild runs from the volume.
                remote_test_compose "run --rm --no-deps -u root $TEST_REST_SERVICE sh -c 'cd /var/lupin && npm ci --ignore-scripts --no-audit --no-fund --cache /tmp/npm-cache && node_modules/.bin/esbuild --version'"
                ;;
            seed-companions)
                shift
                TS_SEED_ARG="${1:-}"
                case "$TS_SEED_ARG" in ""|--check) ;; *) die "test-server seed-companions takes --check or nothing, not '$TS_SEED_ARG'" ;; esac
                # Row 8d67e474: TEST_SEED_PIPE, at the top of this file.
                if [ "$TS_SEED_ARG" = "--check" ]; then
                    remote_script "count the companions in the :7999 database (read-only, no value printed)" "$TEST_SEED_EXPORT --check"
                else
                    remote_script "copy the companions from the :7999 database into $TEST_PGVECTOR_CONTAINER (lupin_db_test)" "$TEST_SEED_PIPE"
                fi
                ;;
            up-db)    remote_test_compose "up -d $TEST_PGVECTOR_CONTAINER" ;;   # roles needs this container running, before the app
            # up is how a rebuilt test database comes back, so it waits for /health (the app migrates the schema at start)
            # and then copies the companions in (row 114e469a).
            up)
                remote_test_compose "up -d $TEST_SERVICES" || die "test-server up failed; companions not copied"
                remote_script "wait for /health on :$TEST_PORT, then copy the companions" \
                    "for i in \$(seq 1 180); do if python3 -c \"import urllib.request; urllib.request.urlopen('http://localhost:$TEST_PORT/health', timeout=2)\" 2>/dev/null; then echo \"$TEST_REST_SERVICE healthy after \$i poll(s)\"; break; fi; [ \$i -eq 180 ] && { echo 'ERROR: /health did not answer within 180s; companions not copied' >&2; exit 1; }; sleep 1; done && ( $TEST_SEED_PIPE )"
                ;;
            # --no-deps: the database container is already up and a recreate of the app must not touch it.
            recreate) remote_test_compose "up -d --force-recreate --no-deps $TEST_REST_SERVICE" ;;
            down)     remote_test_compose "stop $TEST_SERVICES" ;;
            status)   remote_test_compose "ps $TEST_SERVICES" ;;
            logs)     remote_test_compose "logs -f --tail=200 $TEST_REST_SERVICE" ;;
            refresh)
                # Poll /health on the VM itself, so the IAP tunnel and the firewall rule are not needed.
                remote_script "restart $TEST_REST_SERVICE and poll /health on :$TEST_PORT" \
                    "cd $VM_ROOT && sudo docker compose -f $COMPOSE_FILE -f $TEST_COMPOSE_FILE --env-file $ENV_FILE restart $TEST_REST_SERVICE && for i in \$(seq 1 180); do if python3 -c \"import urllib.request; urllib.request.urlopen('http://localhost:$TEST_PORT/health', timeout=2)\" 2>/dev/null; then echo \"OK: $TEST_REST_SERVICE healthy after \$i poll(s)\"; exit 0; fi; sleep 1; done; echo 'ERROR: /health did not answer within 180s' >&2; sudo docker logs --tail 50 $TEST_REST_SERVICE >&2; exit 1"
                ;;
            idle)
                # venue_idle is standard library only; the exit code rides back through ssh.
                remote_script "venue_idle --port $TEST_PORT" \
                    "cd $VM_ROOT && PYTHONPATH=src python3 -m cosa.rest.venue_idle --port $TEST_PORT"
                ;;
            roles)
                shift
                TS_ROLE_ARG="${1:-}"
                case "$TS_ROLE_ARG" in
                    ""|--apply|--check|--grants-only) ;;
                    *) die "test-server roles takes --apply, --check or --grants-only (no argument is a dry run), not '$TS_ROLE_ARG'" ;;
                esac
                # Needs root only to read the password files; the psql step is `docker exec` into the local pgvector.
                remote_script "db_roles $TS_ROLE_ARG against $TEST_PGVECTOR_CONTAINER" \
                    "cd $VM_ROOT && sudo env LUPIN_ROOT=$VM_ROOT PYTHONPATH=src python3 -m cosa.utils.db_roles --app-pw-file $TEST_SECRETS_DIR/db_app_password --host-pw-file $TEST_SECRETS_DIR/db_host_password --test-pw-file $TEST_SECRETS_DIR/db_test_password --psql 'docker exec -i $TEST_PGVECTOR_CONTAINER psql -U lupin_dev -d lupin_db_dev' $TS_ROLE_ARG"
                ;;
            *) die "test-server needs one of: prep | node-modules | seed-companions | up-db | up | recreate | down | status | logs | refresh | idle | roles" ;;
        esac
        ;;

    -h|--help|help)
        usage
        ;;

    *)
        die "unknown subcommand: $SUBCMD  (try: lupin-vm.sh --help)"
        ;;
esac
