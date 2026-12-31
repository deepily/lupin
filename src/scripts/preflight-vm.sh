#!/bin/bash
#
# preflight-vm.sh — assert the DEPLOYMENT CONTRACT of a Lupin VM (task 47c4801b).
#
# Design of record: src/rnd/v0.1.9/2026.07.26-vm-bring-up-automation-preflight-design.md
# Config analysis:  src/rnd/v0.1.9/2026.07.26-configuration-splintering-analysis.md
#
# WHY THIS EXISTS
#   Five days of lupin-host-test debugging produced 30 distinct defects. Only 5 were
#   code bugs; 25 were environment or configuration. A :8000 end-to-end run is
#   structurally blind to all 25 — it runs on the same host, where the host user IS
#   uid 1001 and the keys are the originals. This is the instrument for the other 25.
#
#   The hazard that justifies it: "lupin-vm.sh deploy runs up -d --force-recreate
#   WITHOUT --no-deps" was written into the runbook on 2026-07-25 with the words
#   "Filing recommended". It was never filed, and it took :7999 down on 2026-07-26 in
#   the next session's first deploy. PROSE IS NOT A GUARD.
#
# RUNS ON THE VM. Ship it there and execute in ONE ssh round-trip; 30 probes each
# paying its own round-trip would take minutes.
#
# PHASES (Rick's ruling, 2026-07-26 — run BOTH arms so a failure can be attributed):
#   --phase pre    is this VM fit to deploy ONTO?  (layers A, C, E + the B3 payloads)
#                  skips B-parity  (HEAD is about to change; asserting the old ref
#                  is meaningless) and skips D (probing a server about to restart)
#   --phase post   everything, parity included
#   --phase full   everything (the default, for a standalone run)
#
#   A BLOCK in PRE should stop a deploy before it touches anything.
#   A BLOCK in POST reports loudly and does NOT roll back — a rollback on a
#   half-applied deploy is more dangerous than a named failure.
#
# ASSERT-ONLY (Rick's ruling): every failure prints an executable remedy. Nothing is
# repaired. An assertion that has never been proven to fail cannot be trusted to fix.
#
# Exit codes:
#   0 — no blocking failures (WARNs are non-blocking)
#   1 — one or more blocking failures
#   2 — preflight itself could not run
#
# Usage:
#   src/scripts/preflight-vm.sh [--phase pre|post|full] [-v]
#

set -uo pipefail

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
LIB="$SCRIPT_DIR/lib/preflight-vm-lib.sh"
[ -r "$LIB" ] || { printf '[ABORT] cannot read %s\n' "$LIB" >&2; exit 2; }
# shellcheck source=lib/preflight-vm-lib.sh
source "$LIB"

REPO_ROOT="${LUPIN_ROOT:-$( cd "$SCRIPT_DIR/../.." && pwd )}"
MANIFEST="$REPO_ROOT/src/conf/vm-unversioned-manifest.tsv"
CONTRACT="$REPO_ROOT/src/conf/env-contract.tsv"
# Every remedy that re-registers the voice server names the dev-box verb, never the bare installer.
# The bare installer registers Lupin:+Development; the verb passes the block the :7999 container reads.
VOICE_INSTALL="from the dev box: src/scripts/lupin-vm.sh install-voice"

PHASE="full"
VERBOSE=false
CONTAINER="${PREFLIGHT_VM_CONTAINER:-lupin-rest-cloud-gpu}"
COMPOSE_FILE="${PREFLIGHT_VM_COMPOSE:-$REPO_ROOT/docker-compose.cloud-gpu.yml}"
# The compose SERVICE name. A remedy line runs `docker compose ... up <service>`, and compose
# refuses a container name there ("no such service") and restarts nothing. Order: an explicit
# override; the label compose put on the running container; the service the compose file gives
# this container_name. With none of them the remedy prints a placeholder rather than a guess.
SERVICE="${PREFLIGHT_VM_SERVICE:-}"
if [ -z "$SERVICE" ] && command -v docker >/dev/null 2>&1; then
    SERVICE="$( docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' "$CONTAINER" 2>/dev/null || printf '' )"
fi
[ -n "$SERVICE" ] || SERVICE="$( pfv_compose_service "$COMPOSE_FILE" "$CONTAINER" 2>/dev/null || printf '' )"
[ -n "$SERVICE" ] || SERVICE="<service of $CONTAINER in $( basename "$COMPOSE_FILE" )>"
# The env file compose is invoked with. C6's bootstrap exemption (row e7048496) asks
# this file whether a var missing from the RUNNING container will be supplied by the
# imminent recreate, so it needs the real path, not just a basename for a remedy line.
ENV_FILE="${PREFLIGHT_VM_ENVFILE:-$REPO_ROOT/cloud-gpu.env}"
VM_PREFIX="${PREFLIGHT_VM_PREFIX:-/mnt/lupin-data}"
FLEET_ROSTER="${PREFLIGHT_VM_FLEET_ROSTER:-$HOME/.claude/fleet-roster.env}"
APP_URL="${PREFLIGHT_VM_APP_URL:-http://localhost:7999}"
ARBITER_URL="${PREFLIGHT_VM_ARBITER_URL:-http://localhost:8001}"

while [ $# -gt 0 ]; do
    case "$1" in
        --phase) PHASE="${2:-full}"; shift 2 ;;
        -v|--verbose) VERBOSE=true; shift ;;
        -h|--help) sed -n '2,50p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) printf '[ABORT] unknown argument: %s\n' "$1" >&2; exit 2 ;;
    esac
done
case "$PHASE" in pre|post|full) ;; *) printf '[ABORT] bad --phase: %s\n' "$PHASE" >&2; exit 2 ;; esac

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BOLD='\033[1m'; NC='\033[0m'
blocking=0; warned=0; passed=0; skipped=0

say_ok()   { printf "${GREEN}[OK]${NC}    %s\n" "$1"; passed=$(( passed + 1 )); }
say_fail() { printf "${RED}[FAIL]${NC}  %s\n" "$1"; blocking=$(( blocking + 1 )); }
say_warn() { printf "${YELLOW}[WARN]${NC}  %s\n" "$1"; warned=$(( warned + 1 )); }
say_unk()  { printf "${YELLOW}[UNKN]${NC}  %s\n" "$1"; }
say_head() { printf "\n${BOLD}== %s ==${NC}\n" "$1"; }
remedy()   { printf "        ${BOLD}remedy:${NC} %s\n" "$1"; }
dbg()      { [ "$VERBOSE" = true ] && printf "        \$ %s\n" "$*" >&2; return 0; }

# report <outcome> <tier> <message> [remedy]
#   Routes every probe through pfv_classify_probe so UNKNOWN can never be folded
#   into a pass — the rule that a deleted Cloud SQL socket violated by reporting
#   "healthy" for hours on 2026-07-26.
report() {
    local outcome="$1" tier="$2" msg="$3" fix="${4:-}"
    local label rc
    label="$( pfv_classify_probe "$outcome" "$tier" )"; rc=$?
    case "$label" in
        OK)            say_ok   "$msg" ;;
        WARN)          say_warn "$msg"; [ -n "$fix" ] && remedy "$fix" ;;
        FAIL)          say_fail "$msg"; [ -n "$fix" ] && remedy "$fix" ;;
        UNKNOWN-WARN)  say_unk  "$msg (could not determine)"; warned=$(( warned + 1 ));
                       [ -n "$fix" ] && remedy "$fix" ;;
        UNKNOWN-BLOCK) say_unk  "$msg (could not determine — treated as blocking)"
                       blocking=$(( blocking + 1 )); [ -n "$fix" ] && remedy "$fix" ;;
    esac
    return $rc
}

layer_runs() { pfv_phase_includes "$PHASE" "$1"; }
note_skip()  { skipped=$(( skipped + 1 )); [ "$VERBOSE" = true ] && printf "        (layer %s skipped in phase %s)\n" "$1" "$PHASE"; return 0; }

printf "${BOLD}Lupin VM preflight${NC} — phase=%s container=%s\n" "$PHASE" "$CONTAINER"
printf "repo=%s\n" "$REPO_ROOT"

# ══════════════════════════════════════════════════════════════════════════
# LAYER A — host / OS
# ══════════════════════════════════════════════════════════════════════════
if layer_runs A; then
say_head "A. Host / OS"

# A0 — the instrument must not lie about the environment.
#      `gcloud ssh --command` opens a NON-LOGIN shell that does not source ~/.bashrc,
#      so a naive `env` check reports MISSING on a perfectly-configured VM. Read the
#      env the way a login shell would, and SAY which surface was read.
#      MEASURED 2026-07-26, first live run: SOURCING IS NOT ENOUGH. Debian's stock
#      ~/.bashrc opens with `case $- in *i*) ;; *) return;; esac` — a non-interactive
#      guard that returns before any export. So `source ~/.bashrc` from this script is
#      a NO-OP, and every var read as UNSET on a correctly-configured VM. The first
#      run of this preflight reported 12 false UNSETs for exactly that reason.
#      Fix: source it, then for anything still unset, eval the `export NAME=` lines
#      out of the file directly — and SAY which surface supplied the value.
ENV_SURFACE="current shell"
if [ -r "$HOME/.bashrc" ] && [ -z "${LUPIN_ROOT:-}" ]; then
    dbg "sourcing ~/.bashrc (non-login shell detected: LUPIN_ROOT unset)"
    # shellcheck disable=SC1090
    source "$HOME/.bashrc" >/dev/null 2>&1 || true
    ENV_SURFACE="~/.bashrc sourced"
fi

# pfv_hydrate_from_bashrc <VARNAME> — last-resort read for a var the non-interactive
# guard hid. Only ever SETS a var that is currently empty; never overrides a live value.
pfv_hydrate_from_bashrc() {
    local name="$1" line
    [ -z "$( eval "printf '%s' \"\${$name:-}\"" )" ] || return 0
    [ -r "$HOME/.bashrc" ] || return 1
    line="$( grep -E "^[[:space:]]*export[[:space:]]+$name=" "$HOME/.bashrc" 2>/dev/null | tail -1 )"
    [ -n "$line" ] || return 1
    eval "$line" >/dev/null 2>&1 || return 1
    return 0
}

# A1 — every REQUIRED var in the contract, validated against its declared shape.
if [ -r "$CONTRACT" ]; then
    while IFS= read -r row; do
        [ -n "$row" ] || continue
        name="$(  pfv_contract_field "$row" 1 )" || { say_fail "malformed env-contract row: $row"; continue; }
        surface="$( pfv_contract_field "$row" 2 )"
        writer="$( pfv_contract_field "$row" 3 )"
        shape="$( pfv_contract_field "$row" 4 )"
        req="$(   pfv_contract_field "$row" 5 )"
        # CONTAINER-surface vars cannot be read from the host shell; check C6 asserts
        # them inside the container. That delegation is REAL as of 2026-07-27 (row
        # b5ca8fd5) — it was not when this line was written. The comment then said
        # "asserted in layer C" while layer C hand-coded four vars and never read the
        # contract, so a reader auditing coverage stopped here satisfied. It was
        # true-by-coincidence for 2 of 2 rows and became false for 8 of 11 the day
        # nine more CONTAINER rows landed. PROSE IS NOT A DELEGATION.
        [ "$surface" = "CONTAINER" ] && continue
        # COMPOSE-surface vars are read by compose from the env-file at container
        # CREATE and consumed OUTSIDE any `environment:` block (group_add, a mount
        # source). They are never exported into the operator's shell, so asking the
        # host shell about them reports UNSET about a variable that is doing its job.
        # C6 asserts them, by the only witness that can see them: compose's own
        # `${VAR:?}` regime plus a container that actually came up.
        [ "$surface" = "COMPOSE" ] && continue
        # Resolve OPTIONAL / REQUIRED / OPTIONAL_UNLESS:<VAR>=<VAL> against the LIVE
        # env before choosing a tier — a conditionally-required var is only required
        # when its condition holds.
        eff_req="$( pfv_req_effective "$req" )"
        tier="BLOCK"; [ "$eff_req" = "OPTIONAL" ] && tier="WARN"
        src="$ENV_SURFACE"
        if pfv_hydrate_from_bashrc "$name"; then
            [ "$src" = "$ENV_SURFACE" ] && src="~/.bashrc export line (the non-interactive guard hid it)"
        fi
        value="$( eval "printf '%s' \"\${$name:-}\"" )"
        # The remedy comes from the var's own writer column, NOT from a constant.
        # Four contract vars are not push-env's to write, and telling the operator
        # to run push-env for those is a remedy that cannot clear its own alarm.
        remedy="$( pfv_contract_remedy "$writer" "$name" )"
        pfv_shape_matches "$value" "$shape" "$VM_PREFIX"; rc=$?
        case $rc in
            0) report pass    "$tier" "$name set and matches $shape   [from: $src]" ;;
            1) report fail    "$tier" "$name = '$value' does NOT match shape $shape" \
                              "$remedy" ;;
            2) # UNSET. An OPTIONAL var that is absent is COMPLIANT — reporting it as
               # UNKNOWN made a reader triage a non-defect every run, and printed a
               # remedy for three vars that are unset on the dev box too, so the
               # remedy could never clear its own alarm. Only a REQUIRED (or
               # conditionally-required, condition HOLDING) var earns the unknown.
               if [ "$eff_req" = "OPTIONAL" ]; then
                   report pass "$tier" "$name unset — OPTIONAL, absent is compliant (surface: $surface)"
               else
                   report unknown "$tier" "$name is UNSET (surface: $surface)" \
                                  "$remedy"
               fi ;;
        esac
    done < <( pfv_parse_manifest "$CONTRACT" )
else
    report unknown BLOCK "env contract unreadable at $CONTRACT" "deploy the repo to the VM"
fi

# A2/A3 — the CC venv trap: $LUPIN_ROOT/.venv is a SYMLINK to the arbiter's venv.
CC_VENV="${LUPIN_CC_VENV:-${LUPIN_ROOT:-$REPO_ROOT}/.venv}"
if [ -e "$CC_VENV" ]; then
    is_link=false; [ -L "$CC_VENV" ] && is_link=true
    venv_uid="$( stat -c '%u' "$CC_VENV" 2>/dev/null || printf '' )"
    my_uid="$( id -u )"
    pfv_venv_is_foreign "$CC_VENV" "$is_link" "$venv_uid" "$my_uid"; rc=$?
    case $rc in
        0) report pass BLOCK "CC venv $CC_VENV is not a foreign symlink" ;;
        1) report fail BLOCK "CC venv $CC_VENV is a SYMLINK owned by uid $venv_uid (not $my_uid) — this is the arbiter's venv" \
                        "$VOICE_INSTALL (it registers against \$HOME/.venv-lupin-mcp)" ;;
        2) report fail WARN "CC venv $CC_VENV is a symlink (owned by you) — verify it points where you think" \
                        "readlink -f $CC_VENV" ;;
    esac
    py="$CC_VENV/bin/python"
    if [ -x "$py" ]; then
        pyver="$( "$py" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null )"
        [ "$pyver" = "3.13" ] \
            && report pass BLOCK "CC venv python is $pyver" \
            || report fail BLOCK "CC venv python is '$pyver', expected 3.13" \
                          "uv venv --python 3.13 --clear $CC_VENV"
        missing=""
        for mod in fastmcp requests pydantic regex pytz; do
            "$py" -c "import $mod" >/dev/null 2>&1 || missing="$missing $mod"
        done
        [ -z "$missing" ] \
            && report pass BLOCK "CC venv host closure importable (fastmcp requests pydantic regex pytz)" \
            || report fail BLOCK "CC venv missing:$missing" \
                          "$py -m pip install fastmcp==2.14.2 requests pydantic regex pytz"
        # The reuse lookups import the SDK inside the voice server, so a venv without it fails each lookup.
        # A warning before a deploy, which may be bringing the first installer that provides it.
        sdk_tier="BLOCK"; [ "$PHASE" = "pre" ] && sdk_tier="WARN"
        if sdk_want="$( pfv_pinned_version "$REPO_ROOT/pyproject.toml" claude-agent-sdk )"; then
            sdk_got="$( "$py" -c 'import claude_agent_sdk, importlib.metadata as m; print( m.version( "claude-agent-sdk" ) )' 2>/dev/null )"
            [ "$sdk_got" = "$sdk_want" ] \
                && report pass "$sdk_tier" "CC venv claude-agent-sdk is $sdk_want" \
                || report fail "$sdk_tier" "CC venv claude-agent-sdk is '${sdk_got:-not importable}', pyproject.toml pins $sdk_want" "$VOICE_INSTALL"
        else
            report unknown "$sdk_tier" "no single claude-agent-sdk pin in $REPO_ROOT/pyproject.toml" "restore the pin line, then $VOICE_INSTALL"
        fi
    else
        report unknown BLOCK "no python at $py" "provision it: uv venv --python 3.13 $CC_VENV"
    fi
else
    report unknown BLOCK "CC venv $CC_VENV does not exist" "from the dev box: src/scripts/lupin-vm.sh push-env, then src/scripts/lupin-vm.sh install-voice"
fi

# A3b — the voice server's registration carries the settings pointer (row c9252819).
# Without it a spawned worker gets no model and runs on the user's default, silently.
# Two files can register the server: the user's ~/.claude.json (user scope and each
# local scope) and the repo's .mcp.json (project scope). Both go through one check.
# The remedy is the dev-box verb, not the bare installer: the installer needs PATH and
# LUPIN_CC_VENV set, and a non-login ssh shell sets neither.
CLAUDE_JSON="${PREFLIGHT_VM_CLAUDE_JSON:-$HOME/.claude.json}"
PROJECT_MCP_JSON="${PREFLIGHT_VM_PROJECT_MCP_JSON:-$REPO_ROOT/.mcp.json}"
# The block every registration must name: the one the compose file gives the :7999 app container.
# A registration that resolves but names another block makes the host spawn gate read that block's
# fleet cap and skeleton setting while the app reads this one. Its own variable, not $CONTAINER,
# because the container the other checks inspect can be pointed elsewhere.
APP_CONTAINER="${PREFLIGHT_VM_APP_CONTAINER:-lupin-rest-cloud-gpu}"
APP_BLOCK="$( pfv_compose_container_block "$COMPOSE_FILE" "$APP_CONTAINER" )"; APP_BLOCK_RC=$?
# install-voice rewrites the user-scope entry only. The other two scopes are fixed by hand.
VOICE_REMEDY="$VOICE_INSTALL; a local-scope entry is removed with: claude mcp remove cosa-voice -s local (run in that project directory); an entry in a project .mcp.json is removed by hand"

# $1 = file, $2 = what a file with no registration is worth: "warn" or "silent",
# $3 = the scope name of the file's top-level entry ("user" or "project").
# A host nobody runs Claude Code on has no ~/.claude.json, and most trees have no
# .mcp.json, so "nothing registered here" never blocks. Everything else that is not a
# pass does: a missing variable, a value that names nothing, a file of the wrong shape,
# and a file or reader that could not be read at all.
voice_registration_check() {
    local file="$1" when_none="$2" top="$3" out rc scope value why bad="" drift="" block
    out="$( pfv_mcp_registration_env "$file" cosa-voice LUPIN_CONFIG_MGR_CLI_ARGS "$top" )"; rc=$?
    case $rc in
        0) while IFS=$'\t' read -r scope value; do
               if why="$( pfv_config_mgr_args_resolve "$value" "$REPO_ROOT" )"; then
                   block="$( pfv_config_block_id "$value" )"
                   [ "$APP_BLOCK_RC" -eq 0 ] && [ "$block" != "$APP_BLOCK" ] && drift="$drift[$scope: $block] "
               else
                   bad="$bad[$scope: $why] "
               fi
           done <<< "$out"
           if [ -n "$bad" ]; then
               report fail BLOCK "cosa-voice registration in $file carries LUPIN_CONFIG_MGR_CLI_ARGS but it does not resolve: $bad— spawned workers get no model" \
                            "$VOICE_REMEDY"
           elif [ "$APP_BLOCK_RC" -ne 0 ]; then
               report unknown BLOCK "cosa-voice registration in $file resolves, but $( basename "$COMPOSE_FILE" ) gives $APP_CONTAINER no readable config_block_id (rc=$APP_BLOCK_RC; 1 = no such container_name, 2 = no single block), so the block it must match is unknown" \
                              "grep -n 'container_name: $APP_CONTAINER\|LUPIN_CONFIG_MGR_CLI_ARGS' $COMPOSE_FILE"
           elif [ -n "$drift" ]; then
               report fail BLOCK "cosa-voice registration in $file names another block than $APP_CONTAINER reads ($APP_BLOCK): $drift— the host spawn gate enforces that block's fleet cap and skeleton setting" \
                            "$VOICE_REMEDY"
           else
               report pass BLOCK "cosa-voice registration in $file carries LUPIN_CONFIG_MGR_CLI_ARGS and it resolves to $APP_BLOCK, the block $APP_CONTAINER reads ($( printf '%s' "$out" | tr '\t\n' ' ;' ))"
           fi ;;
        1) report fail BLOCK "cosa-voice is registered in $file without a usable LUPIN_CONFIG_MGR_CLI_ARGS (scope: $( printf '%s' "$out" | tr '\n' ';' )) — spawned workers get no model and run on the user default" \
                        "$VOICE_REMEDY" ;;
        2) if [ "$when_none" = warn ]; then
               report unknown WARN "no cosa-voice registration in $file" "$VOICE_INSTALL"
           fi ;;
        3) report unknown BLOCK "$file, or a cosa-voice entry in it, is not the shape Claude Code writes (reader rc=3), so the registration is unread" \
                           "python3 -m json.tool $file — if that prints cleanly, a cosa-voice entry in it is not an object; look at mcpServers and projects.*.mcpServers" ;;
        *) report unknown BLOCK "the registration reader could not read $file (reader rc=$rc), so the cosa-voice registration is unread" \
                           "ls -l $file; python3 --version" ;;
    esac
}
voice_registration_check "$CLAUDE_JSON" warn user
voice_registration_check "$PROJECT_MCP_JSON" silent project

# The reuse lookups are packed only when the registration sets a pack size; install-voice writes one.
# A missing or unreadable file is already reported above, so only a registration that exists is judged here.
pack_tier="BLOCK"; [ "$PHASE" = "pre" ] && pack_tier="WARN"
pack_out="$( pfv_mcp_registration_env "$CLAUDE_JSON" cosa-voice LUPIN_REUSE_JEV_PACK_SIZE user )"; pack_rc=$?
case $pack_rc in
    0) pack_bad="$( printf '%s\n' "$pack_out" | awk -F'\t' '$2 !~ /^[1-9][0-9]*$/ { printf "[%s: %s] ", $1, $2 }' )"
       [ -z "$pack_bad" ] \
           && report pass "$pack_tier" "cosa-voice registration sets the reuse pack size" \
           || report fail "$pack_tier" "cosa-voice registration has a reuse pack size that is not a positive whole number: $pack_bad" "$VOICE_REMEDY" ;;
    1) report fail "$pack_tier" "cosa-voice is registered without LUPIN_REUSE_JEV_PACK_SIZE (scope: $( printf '%s' "$pack_out" | tr '\n' ';' ))" "$VOICE_REMEDY" ;;
esac

# A4/A5 — the CC session-bridge surface (persona-404's two halves).
SESSIONS_DIR="${LUPIN_HOST_SESSIONS_DIR:-$HOME/.claude/lupin-sessions}"
if [ -d "$SESSIONS_DIR" ]; then
    dmode="$( stat -c '%a' "$SESSIONS_DIR" 2>/dev/null || printf '' )"
    pfv_mode_matches "$dmode" "2770"; rc=$?
    case $rc in
        0) report pass BLOCK "sessions dir is 2770 (setgid)" ;;
        1) report fail BLOCK "sessions dir mode is $dmode, expected 2770 (setgid)" \
                        "chmod 2770 $SESSIONS_DIR" ;;
        2) report unknown BLOCK "could not stat $SESSIONS_DIR" "ls -ld $SESSIONS_DIR" ;;
    esac
    bad_bridges=""
    for f in "$SESSIONS_DIR"/cc-*.json; do
        [ -e "$f" ] || continue
        m="$( stat -c '%a' "$f" 2>/dev/null )"
        case "$m" in 660|664|0660|0664) ;; *) bad_bridges="$bad_bridges $(basename "$f"):$m" ;; esac
    done
    [ -z "$bad_bridges" ] \
        && report pass BLOCK "all cc-*.json bridges are group-writable" \
        || report fail BLOCK "bridges not group-writable:$bad_bridges" \
                      "chmod 660 $SESSIONS_DIR/cc-*.json"
else
    report unknown BLOCK "sessions dir $SESSIONS_DIR missing" "mkdir -p $SESSIONS_DIR && chmod 2770 $SESSIONS_DIR"
fi

# A6 — git ignores a MISSING excludesfile with NO warning, so the patterns
#      silently stop applying (including **/.claude/settings.local.json).
exc="$( git config --global core.excludesfile 2>/dev/null || printf '' )"
if [ -z "$exc" ]; then
    report fail WARN "git core.excludesfile is not set" "git config --global core.excludesfile '~/.gitignore_global'"
else
    exc_resolved="${exc/#\~/$HOME}"
    [ -r "$exc_resolved" ] \
        && report pass WARN "core.excludesfile resolves to a readable file" \
        || report fail WARN "core.excludesfile='$exc' does not resolve to a readable file (git ignores this SILENTLY)" \
                      "ship the file, or: git config --global core.excludesfile '~/.gitignore_global'"
fi

# A7 — git on this VM runs as ROOT via sudo (the repo dirs are uid 1001 and the
#      SSH user cannot write them), so the safe.directory exception must exist for
#      the identity git ACTUALLY RUNS AS, not for the login user.
for d in "$REPO_ROOT" "${PLANNING_IS_PROMPTING_ROOT:-}"; do
    [ -n "$d" ] && [ -d "$d" ] || continue
    # NB tier=WARN, deliberately. The sanctioned tooling (lupin-vm.sh push-bundle)
    # passes `-c safe.directory=` INLINE on every call, so a missing root-side entry
    # does NOT break the supported path — it only bites a bare `sudo git` typed by
    # hand. Reporting it as BLOCK was this check's first-run defect: it failed a VM
    # whose supported workflow was entirely healthy.
    root_safe_dirs="$( sudo -n git config --global --get-all safe.directory 2>/dev/null )"
    if grep -qxF "$d" <<< "$root_safe_dirs"; then
        report pass WARN "safe.directory registered for $d in root's gitconfig"
    else
        report fail WARN "no root-side safe.directory for $d — a bare 'sudo git -C $d' will refuse (the tooling passes it inline, so this is not blocking)" \
                      "sudo git config --global --add safe.directory $d"
    fi
done
# A8 — the Stop-hook poke is silently OFF without a heartbeat block (row 31344c5f).
#      heartbeat_settings.py defaults enabled=False, so a VM whose settings.json lacks
#      the block never pokes a stalled seat — and nothing says so. Applied by hand on
#      lupin-host-test 2026-09-30; this is the assertion that keeps it there.
CC_SETTINGS="${PREFLIGHT_VM_CC_SETTINGS:-$HOME/.claude/settings.json}"
if command -v python3 >/dev/null 2>&1; then
    hb_out="$( pfv_heartbeat_settings_status "$CC_SETTINGS" )"; hb_rc=$?
    case $hb_rc in
        0) report pass BLOCK "settings.json heartbeat.enabled + owed_source_from_store + task_store.enabled all true" ;;
        1) report fail BLOCK "settings.json not wired for the Stop poke / task store — not true: $hb_out" \
                      "python3 -c \"import json,os;p=os.path.expanduser('$CC_SETTINGS');d=json.load(open(p));d.setdefault('heartbeat',{}).update(enabled=True,owed_source_from_store=True);d.setdefault('task_store',{})['enabled']=True;json.dump(d,open(p,'w'),indent=2)\"   # back the file up first" ;;
        *) report unknown BLOCK "cannot read the heartbeat block: $hb_out ($CC_SETTINGS)" "python3 -m json.tool $CC_SETTINGS" ;;
    esac
else
    report unknown BLOCK "python3 missing — cannot assert the heartbeat settings block" "install python3"
fi

# A9 — without ~/.claude/fleet-roster.env no seat on this VM is a manager, so every
#      manager-gated store write 403s (start-cc-with-tmux.sh derives the persona chain
#      from it). Row 31344c5f. Needs at least one line; per-project coverage is checked
#      in layer C, where the external-project mounts are known.
pfv_roster_declares "$FLEET_ROSTER" ""; ros_rc=$?
case $ros_rc in
    0) report pass BLOCK "fleet-roster.env declares at least one COSA_VOICE_MANAGERS__ line" ;;
    1) report fail BLOCK "$FLEET_ROSTER has no COSA_VOICE_MANAGERS__<PROJECT> line — no seat here is a manager; manager-gated store writes will 403" \
                  "printf 'COSA_VOICE_MANAGERS__<PROJECT>=\"<Persona>\"\n' >> $FLEET_ROSTER   # template: src/conf/fleet-roster.env.template" ;;
    *) report fail BLOCK "$FLEET_ROSTER is missing — no seat here is a manager; manager-gated store writes will 403" \
                  "cp $REPO_ROOT/src/conf/fleet-roster.env.template $FLEET_ROSTER   # then set COSA_VOICE_MANAGERS__<PROJECT>=\"<Persona>\"" ;;
esac
else note_skip A; fi

# ══════════════════════════════════════════════════════════════════════════
# LAYER B — repo parity + the payloads git cannot deliver
# ══════════════════════════════════════════════════════════════════════════
say_head "B. Repo parity + unversioned payloads"

# B3 runs in EVERY phase — a missing payload is exactly what you want to know
# BEFORE deploying, and layer B's phase gate covers only the parity checks.
if [ -r "$MANIFEST" ]; then
    while IFS= read -r row; do
        [ -n "$row" ] || continue
        remote="$( pfv_manifest_field "$row" 2 )" || { say_fail "malformed manifest row: $row"; continue; }
        owner="$(  pfv_manifest_field "$row" 3 )"
        mode="$(   pfv_manifest_field "$row" 4 )"
        req="$(    pfv_manifest_field "$row" 5 )"
        tier="BLOCK"; [ "$req" = "OPTIONAL" ] && tier="WARN"
        case "$remote" in
            */) if [ -d "${remote%/}" ]; then
                    report pass "$tier" "payload dir present: $remote"
                else
                    report fail "$tier" "payload dir MISSING: $remote" \
                                "lupin-vm.sh push-unversioned   # see src/conf/vm-unversioned-manifest.tsv"
                fi ;;
            *)  if [ -e "$remote" ]; then
                    o="$( stat -c '%u:%g' "$remote" 2>/dev/null || printf '' )"
                    m="$( stat -c '%a'    "$remote" 2>/dev/null || printf '' )"
                    pfv_owner_matches "$o" "$owner"; orc=$?
                    pfv_mode_matches  "$m" "$mode";  mrc=$?
                    if [ $orc -eq 0 ] && [ $mrc -eq 0 ]; then
                        report pass "$tier" "payload present with expected owner/mode: $remote"
                    else
                        report fail "$tier" "payload $remote has owner=$o mode=$m (expected $owner / $mode)" \
                                    "sudo chown ${owner/:/:} $remote && sudo chmod $mode $remote"
                    fi
                else
                    report fail "$tier" "payload MISSING: $remote" \
                                "lupin-vm.sh push-unversioned   # see src/conf/vm-unversioned-manifest.tsv"
                fi ;;
        esac
    done < <( pfv_parse_manifest "$MANIFEST" )
else
    report unknown BLOCK "unversioned manifest unreadable at $MANIFEST" "deploy the repo to the VM"
fi

# B4 — the permission stanza is APPLIED, not merely present.
# B3 above proves the SOURCE file arrived. That is half the job: nothing reads it until the
# merge runs, so a shipped-but-unapplied stanza passes B3 and still leaves every session on
# this box stopping to ask permission. This asserts the LIVE settings file carries the rules.
# WARN, not BLOCK: a VM that prompts too much is annoying, not unfit to deploy onto.
PERM_APPLIER="$REPO_ROOT/src/scripts/apply_claude_permissions.py"
PERM_SOURCE="${DEEPILY_DATA_DIR:-}/claude-permissions.json"
if [ -z "${DEEPILY_DATA_DIR:-}" ]; then
    report fail WARN "DEEPILY_DATA_DIR unset — cannot check whether Claude permissions are applied" \
                "lupin-vm.sh push-env   # then open a new shell"
elif [ ! -r "$PERM_SOURCE" ]; then
    report fail WARN "Claude permission stanza absent at $PERM_SOURCE" \
                "lupin-vm.sh push-unversioned"
elif [ ! -r "$PERM_APPLIER" ]; then
    report fail WARN "permission applier missing at $PERM_APPLIER" "deploy the repo to the VM"
elif python3 "$PERM_APPLIER" --source "$PERM_SOURCE" --verify >/dev/null 2>&1; then
    report pass WARN "Claude permissions applied to ~/.claude/settings.json"
else
    report fail WARN "Claude permissions shipped but NOT applied — sessions here will keep prompting" \
                "python3 $PERM_APPLIER   # then restart any live Claude Code session"
fi

# B5 — ORPHANED BYTECODE: a .pyc whose .py is gone (row 70364793, 2026-08-18).
# Deploys move by `git checkout`, and __pycache__ is gitignored, so git DELETES the
# .py and LEAVES the .pyc behind. Nothing in the deploy path removes it and, until
# this check, nothing looked for it. Runs in EVERY phase: PRE finds what the last
# deploy left, POST finds what this one just created — the same defect at both ends.
#
# TIERED BY WHETHER IT CAN EXECUTE, measured on 3.13 (see pfv_pyc_orphan_class):
#   SOURCELESS (sibling pkg/mod.pyc)      -> BLOCK. Python imports and runs it.
#   DEAD       (pkg/__pycache__/mod.pyc)  -> WARN.  Python refuses to import it,
#              but it is still code that no grep, diff or review can see.
# Blocking on the inert form would be an alarm on something that cannot hurt you,
# and a reader who triages one of those stops reading the tier.
PYC_ROOT="${PREFLIGHT_VM_PYC_ROOT:-$REPO_ROOT/src}"
pyc_orphans="$( pfv_scan_orphan_pyc "$PYC_ROOT" )"; pyc_rc=$?
PYC_REMEDY="find $PYC_ROOT -name '__pycache__' -type d -prune -exec rm -rf {} + && find $PYC_ROOT -name '*.pyc' -delete"
if [ $pyc_rc -eq 2 ]; then
    report unknown BLOCK "cannot scan for orphaned bytecode — $PYC_ROOT is not a directory" \
                "deploy the repo to the VM, or set PREFLIGHT_VM_PYC_ROOT"
elif [ $pyc_rc -eq 1 ]; then
    n_live="$( printf '%s\n' "$pyc_orphans" | grep -c '^SOURCELESS' )"
    n_dead="$( printf '%s\n' "$pyc_orphans" | grep -c '^DEAD' )"
    if [ "$n_live" -gt 0 ]; then
        report fail BLOCK "$n_live sourceless .pyc under $PYC_ROOT — Python WILL import these: $( printf '%s\n' "$pyc_orphans" | grep '^SOURCELESS' | cut -f2 | head -3 | tr '\n' ' ' )" \
                    "$PYC_REMEDY"
    fi
    if [ "$n_dead" -gt 0 ]; then
        report fail WARN "$n_dead orphaned .pyc in __pycache__ under $PYC_ROOT — inert, but invisible to every grep and diff: $( printf '%s\n' "$pyc_orphans" | grep '^DEAD' | cut -f2 | head -3 | tr '\n' ' ' )" \
                    "$PYC_REMEDY"
    fi
else
    report pass BLOCK "no orphaned bytecode under $PYC_ROOT"
fi

# B7 — the two git hooks are links to the scripts this checkout ships (Rick, 2026-10-07).
# A hook lives in .git/hooks, which git does not carry, so a fresh clone or an updated VM has
# none until a person makes the links. A guard refuses a Claude seat that writes that folder.
# Every phase: it is cheap, and the time to learn of a missing hook is before work starts.
# WARN, not BLOCK: the merge pyramid runs the same lint gate, so a host without the hook is
# unguarded at commit and push, not unfit to deploy onto.
GIT_HOOKS_DIR="${PREFLIGHT_VM_GIT_HOOKS_DIR:-}"
if [ -z "$GIT_HOOKS_DIR" ]; then
    # --git-path follows core.hooksPath, so this is the folder git itself would run hooks from.
    hooks_path="$( git -c "safe.directory=$REPO_ROOT" -C "$REPO_ROOT" rev-parse --git-path hooks 2>/dev/null || printf '' )"
    case "$hooks_path" in
        "")  GIT_HOOKS_DIR="$REPO_ROOT/.git/hooks" ;;
        /*)  GIT_HOOKS_DIR="$hooks_path" ;;
        *)   GIT_HOOKS_DIR="$REPO_ROOT/$hooks_path" ;;
    esac
fi
for hook_row in "pre-commit:pre-commit-chain.sh" "pre-push:pre-push-chain.sh"; do
    hook_name="${hook_row%%:*}"; hook_script="${hook_row##*:}"
    # The remedy names the folder this check read, so it is right when core.hooksPath moves it.
    hook_fix="ln -sf $REPO_ROOT/src/scripts/$hook_script $GIT_HOOKS_DIR/$hook_name   # a person runs this; a Claude seat is refused"
    hook_out="$( pfv_git_hook_status "$GIT_HOOKS_DIR" "$hook_name" "$REPO_ROOT/src/scripts/$hook_script" "$REPO_ROOT" )"
    case "${hook_out%%$'\t'*}" in
        MATCH)
            report pass WARN "git hook $hook_name links to src/scripts/$hook_script" ;;
        NO_SCRIPT)
            report fail WARN "this checkout has no src/scripts/$hook_script — it predates the $hook_name hook" \
                          "update the checkout first (lupin-vm.sh push-bundle <branch> --checkout), then: $hook_fix" ;;
        ABSENT)
            report fail WARN "git hook $hook_name is not installed in $GIT_HOOKS_DIR — nothing checks a ${hook_name#pre-} on this clone" \
                          "$hook_fix" ;;
        NOT_LINK)
            report fail WARN "git hook $hook_name in $GIT_HOOKS_DIR is a file, not a link — it will not follow src/scripts/$hook_script when the checkout updates" \
                          "$hook_fix" ;;
        WRONG_TARGET)
            report fail WARN "git hook $hook_name links to ${hook_out#*$'\t'}, not to src/scripts/$hook_script" \
                          "$hook_fix" ;;
        DANGLING)
            report fail WARN "git hook $hook_name is a dangling link to ${hook_out#*$'\t'} — nothing exists there, so git runs no ${hook_name#pre-} check" \
                          "$hook_fix" ;;
        OUTSIDE)
            report fail WARN "git hook $hook_name links to ${hook_out#*$'\t'}, outside this checkout — it will not follow src/scripts/$hook_script" \
                          "$hook_fix" ;;
        NOT_EXECUTABLE)
            report fail WARN "git hook $hook_name links to src/scripts/$hook_script, which is not executable — git skips it with a warning" \
                          "chmod +x $REPO_ROOT/src/scripts/$hook_script   # a person runs this; a Claude seat is refused" ;;
        *)
            report unknown WARN "git hook $hook_name could not be read in $GIT_HOOKS_DIR" "$hook_fix" ;;
    esac
done

# B9 — ~/.lupin holds secrets: the directory is at most 750, the config and the notification key at most 640
# (Rick, 9 Nov 2026, row 1dcecdb9). push-env creates them that way; this is the witness a rebuilt VM
# does not come back looser. LUPIN_HOME_CONFIG_DIR names another directory, for tests.
LUPIN_CFG_DIR="${LUPIN_HOME_CONFIG_DIR:-$HOME/.lupin}"
for mode_row in "$LUPIN_CFG_DIR:750" "$LUPIN_CFG_DIR/config:640" "$LUPIN_CFG_DIR/notification-api.key:640"; do
    mode_path="${mode_row%:*}"; mode_max="${mode_row##*:}"
    mode_seen="$( stat -c '%a' "$mode_path" 2>/dev/null || printf '' )"
    pfv_mode_within "$mode_seen" "$mode_max"; mode_rc=$?
    case $mode_rc in
        0) report pass BLOCK "$mode_path is $mode_seen, no looser than $mode_max" ;;
        1) report fail BLOCK "$mode_path is $mode_seen, looser than $mode_max" \
                        "chmod $mode_max $mode_path   # or re-run, from the dev box: lupin-vm.sh push-env" ;;
        *) report unknown BLOCK "could not read the mode of $mode_path" "ls -ld $mode_path" ;;
    esac
done

# B8 — the test role's password reaches the VM (row 80513825). Plain mode is a legal state, so this
# is a WARN: tests that create databases then run as DB_USER. The env file is the only witness here;
# whether the Secret Manager secret lupin-db-test-password exists is not checked from the VM.
test_login_state="$( pfv_test_login_env_status "$ENV_FILE" )"
case "$test_login_state" in
    SUPPLIED)
        report pass WARN "$( basename "$ENV_FILE" ) supplies LUPIN_TEST_DB_PASSWORD (value not shown)" ;;
    PLAIN)
        report fail WARN "$( basename "$ENV_FILE" ) does not supply LUPIN_TEST_DB_PASSWORD — tests that create databases run as DB_USER (plain mode)" \
                      "put the VALUE of the Secret Manager secret lupin-db-test-password on a LUPIN_TEST_DB_PASSWORD= line in it (an env file does not run commands, so paste the value; fetch it with: gcloud secrets versions access latest --secret=lupin-db-test-password), or run, from the dev box: lupin-vm.sh push-test-login; then recreate the container; the lupin_test user and the template database must already exist on Cloud SQL" ;;
    *)
        report unknown WARN "$( basename "$ENV_FILE" ) could not be read, so LUPIN_TEST_DB_PASSWORD is unchecked" \
                      "check that $ENV_FILE exists and is readable by this user" ;;
esac

if layer_runs B; then
# B1/B2 — parity. POST-phase only: PRE runs before HEAD changes, so asserting the
# old ref would be meaningless — and a meaningless assertion that passes is worse
# than no assertion, because it reads as coverage.
for pair in "$REPO_ROOT" "${PLANNING_IS_PROMPTING_ROOT:-}"; do
    [ -n "$pair" ] && [ -d "$pair/.git" ] || continue
    # -c safe.directory inline: root's gitconfig lacks the 1001-owned-repo exception,
    # exactly as lupin-vm.sh does it. Without this the read returns nothing and the
    # check reports a FALSE "cannot read HEAD" on a perfectly clean repo.
    head_sha="$( sudo -n git -c "safe.directory=$pair" -C "$pair" rev-parse --short HEAD 2>/dev/null || printf '' )"
    dirty="$(   sudo -n git -c "safe.directory=$pair" -C "$pair" status --porcelain 2>/dev/null | grep -v '^??' | head -5 )"
    if [ -z "$head_sha" ]; then
        report unknown BLOCK "cannot read HEAD of $pair" "sudo git -C $pair rev-parse HEAD"
    elif [ -n "$dirty" ] && [ "$pair" = "$REPO_ROOT" ] && pfv_drift_is_switch_flips "$pair" "$dirty" "$CONTAINER"; then
        report pass BLOCK "$pair at $head_sha differs only by this server's recorded switch flips"
    elif [ -n "$dirty" ]; then
        report fail BLOCK "$pair has TRACKED drift at $head_sha: $( printf '%s' "$dirty" | tr '\n' ' ' )" \
                      "lupin-vm.sh deploy   # reset --hard to the branch (untracked payloads survive)"
    else
        report pass BLOCK "$pair clean at $head_sha"
    fi
done

# B6 — the `.deployed-ref` provenance stamp agrees with the tree it claims to describe
# (row c41ec7e6, 2026-08-24).
#
# WHAT IT IS FOR: the code-sync design promised that "what is running on the VM?" is one
# `cat .deployed-ref`, not a code-grep. B1 above already proves the tree is clean at some
# sha; this proves the FILE THAT ANSWERS THE QUESTION names that same sha.
#
# WHY IT WAS NEEDED: measured on this VM 2026-08-24, the stamp said df611aa7 / 2026-07-13
# while the tree was at 24f8d88f / 2026-08-17 — five weeks apart. `lupin-vm.sh push-bundle`
# moved the tree and never wrote the stamp; only deploy-cloud-test.sh wrote it (retired
# 2026-08-26, row 0d175dac), and that was not the script this VM deploys with.
# push-bundle now stamps, and this is the assertion that keeps the two from drifting
# apart again quietly.
#
# WARN, NOT BLOCK: a wrong stamp does not make the VM unfit to deploy onto — the deploy
# reads git, not this file. What it does is give every later reader a confident wrong
# answer. It ALSO used to make deploy-cloud-test.sh's axis detector diff from a bogus
# baseline, since that detector took its "previous" sha from here — measured, not
# supposed, with the live VM's stale stamp on 2026-08-24:
#
#     dctl_detect_axis 1959ed18 dc4b655d  ->  code   (true baseline: no dep file moved)
#     dctl_detect_axis df611aa7 dc4b655d  ->  deps   (stale stamp: 1257 commits of drift)
#
# i.e. a pure code change routed to a full image rebuild. ⚠️ THAT SECOND EFFECT IS GONE:
# the script and its dctl_detect_axis were retired 2026-08-26 (row 0d175dac) and nothing
# replaced the detector, so the block above is kept as the record of why this check was
# built, not as a live consequence. The FIRST effect — a confident wrong answer for every
# later reader — is unchanged and is what this check still earns its place on.
# A misled operator, not an unsafe deploy — hence WARN. POST-phase with B1/B2 for the same reason
# they are: in PRE the ref is about to move, so the assertion would be noise.
DEPLOYED_REF_FILE="$REPO_ROOT/.deployed-ref"
ref_head="$( sudo -n git -c "safe.directory=$REPO_ROOT" -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || printf '' )"
ref_line="$( head -n1 "$DEPLOYED_REF_FILE" 2>/dev/null || printf '' )"
if [ -z "$ref_head" ]; then
    report unknown WARN "cannot read HEAD of $REPO_ROOT — .deployed-ref cannot be checked" \
                  "sudo git -C $REPO_ROOT rev-parse HEAD"
else
    ref_status="$( pfv_deployed_ref_status "$ref_line" "$ref_head" )"
    case "$ref_status" in
        MATCH)
            report pass WARN ".deployed-ref agrees with HEAD (${ref_head:0:8})" ;;
        ABSENT)
            report fail WARN "no .deployed-ref at $DEPLOYED_REF_FILE — 'what is running here?' has no one-cat answer" \
                          "lupin-vm.sh push-bundle <branch> --checkout   # stamps it" ;;
        MALFORMED)
            report fail WARN ".deployed-ref field 1 is not a 40-hex sha: '$( printf '%s' "$ref_line" | awk '{print $1}' )'" \
                          "lupin-vm.sh push-bundle <branch> --checkout   # rewrites the stamp" ;;
        STALE)
            report fail WARN ".deployed-ref says $( printf '%s' "$ref_line" | awk '{print substr($1,1,8)}' ) but the tree is at ${ref_head:0:8} — the stamp is being trusted and is wrong" \
                          "lupin-vm.sh push-bundle <branch> --checkout   # re-stamps from the VM's own HEAD" ;;
    esac
fi

# B12 — the VM's global ~/.claude/CLAUDE.md is the one in the VM's planning-is-prompting copy (row 138c1c8f, Rick 21 Nov 2026).
# A deploy pushes planning-is-prompting and then that copy's global/CLAUDE.md to ~/.claude/CLAUDE.md. A VM whose global file
# differs from the copy, or has none, runs its seats on stale rules. WARN: the app runs either way, but the seats read the rules.
VM_PIP_GLOBAL="${PLANNING_IS_PROMPTING_ROOT:-/mnt/lupin-data/planning-is-prompting}/global/CLAUDE.md"
VM_USER_GLOBAL="$HOME/.claude/CLAUDE.md"
if [ ! -f "$VM_PIP_GLOBAL" ]; then
    report fail WARN "no $VM_PIP_GLOBAL, so the global CLAUDE.md cannot be checked" \
                  "lupin-vm.sh deploy   # refreshes planning-is-prompting, then the global CLAUDE.md"
elif [ ! -f "$VM_USER_GLOBAL" ]; then
    report fail WARN "no $VM_USER_GLOBAL on the VM, so its seats run with no global rules" \
                  "lupin-vm.sh deploy   # pushes it from planning-is-prompting"
elif cmp -s "$VM_PIP_GLOBAL" "$VM_USER_GLOBAL"; then
    report pass WARN "$VM_USER_GLOBAL matches the planning-is-prompting copy"
else
    report fail WARN "$VM_USER_GLOBAL differs from $VM_PIP_GLOBAL, so the VM's seats run on stale global rules" \
                  "lupin-vm.sh deploy   # pushes it from planning-is-prompting"
fi

# B13 — an interactive shell on the VM gets the Jev key (row a65a6de3, Rick 22 Nov 2026). cctmx hands a seat the key only
# when its launching shell holds JEV_API_TOASTER; push-jev-key writes it to an owner-only file that ~/.bashrc sources.
# WARN: the app runs either way, but every seat's reuse tools answer KEY_UNREADABLE. The value is never read out.
JEV_FILE="$HOME/.lupin/jev.env"
jev_status="$( pfv_jev_key_status "$JEV_FILE" "$HOME/.bashrc" )" || true
case "$jev_status" in
    OK)      report pass WARN "the Jev key file is in place (mode 600) and ~/.bashrc sources it" ;;
    MODE:*)  report fail WARN "$JEV_FILE is mode ${jev_status#MODE:}, not 600; it holds a key" \
                           "chmod 600 $JEV_FILE" ;;
    *)       report fail WARN "the Jev key is not reachable from a new shell ($jev_status: $JEV_FILE), so seats started with cctmx have no key and the reuse tools answer KEY_UNREADABLE" \
                           "from the dev box: src/scripts/lupin-vm.sh push-jev-key" ;;
esac

# B7 — the built esbuild bundles are on the checkout (bug 527fec6e).
# The compose file bind-mounts this checkout's ./src over the image's, so the bundles baked into the image are
# hidden, and static/dist/ is gitignored so a code sync does not carry it. A script 404s and the feature it
# carries never shows (measured 2026-10-20: the VM held multiplexer only, so the doc viewer lost its podcast button).
# PHASE-AWARE TIER, like the schema check: BLOCK once the deploy has run (post, full), WARN in pre, because the
# deploy that is about to run is what ships them.
DIST_REQUIRED="multiplexer console doc-podcast explainer-preview"
dist_tier="BLOCK"; [ "$PHASE" = "pre" ] && dist_tier="WARN"
dist_present="$( pfv_dist_present "$REPO_ROOT/src/lupin_app/static/dist" "$DIST_REQUIRED" )"
dist_stamp="$( head -n 1 "$REPO_ROOT/src/lupin_app/static/dist/.dist-stamp" 2>/dev/null || printf '' )"
dist_status="$( pfv_dist_status "$DIST_REQUIRED" "$dist_present" "$dist_stamp" "$ref_head" )"
case "$dist_status" in
    OK)
        report pass "$dist_tier" "built bundles present on the checkout: $DIST_REQUIRED" ;;
    STALE:*)
        report fail "$dist_tier" "built bundles are not known to match the source (${dist_status#STALE: }), so the pages serve old code"                       "lupin-vm.sh push-dist   # rebuilds when stale, then ships and stamps" ;;
    *)
        report fail "$dist_tier" "built bundles absent from $REPO_ROOT/src/lupin_app/static/dist (${dist_status#MISSING:}), so the pages that load them lose that feature"                       "lupin-vm.sh push-dist   # from a checkout where npm run build has run" ;;
esac

# B4 — a committed .mcp.json with absolute dev paths pollutes every checkout.
if sudo -n git -c "safe.directory=$REPO_ROOT" -C "$REPO_ROOT" ls-files --error-unmatch .mcp.json >/dev/null 2>&1; then
    report fail WARN ".mcp.json is TRACKED — it must not be (cosa-voice is a per-machine USER-scope MCP)" \
                  "git rm --cached .mcp.json && echo .mcp.json >> .gitignore"
else
    report pass WARN ".mcp.json is not tracked"
fi

# B10 — the vector-refresh-lupin cron is installed for THIS user (row c22e5ec1). `install-refresh-cron vm` is a separate
# step that nothing reported on. WARN: a missing cron stops no deploy. Assert-only: the remedy is a line a person runs.
cron_text="$( crontab -l 2>/dev/null || printf '' )"
if pfv_cron_status "$cron_text" >/dev/null; then
    report pass WARN "the reuse-vector-refresh-lupin cron line is in this user's crontab"
else
    report fail WARN "the reuse-vector-refresh-lupin cron line is NOT in this user's crontab, so the vector index is never refreshed" \
                  "from the dev box: src/scripts/lupin-vm.sh install-refresh-cron vm"
fi

# B14 — every cron job runs through cron-job.sh, and it needs an interpreter that can import what job_run needs
# (row 264a6318). The VM's checkout .venv is the arbiter venv, which lacks requests, and the context tick crashed on
# every run for two days with nothing saying so. PHASE-AWARE TIER like B7's bundles: BLOCK once the deploy has run,
# WARN in pre, where the old script may predate --which-python.
cron_py_tier="BLOCK"; [ "$PHASE" = "pre" ] && cron_py_tier="WARN"
cron_py="$( pfv_cron_python_status "$REPO_ROOT/src/scripts/cron-job.sh" )"
case "$cron_py" in
    OK:*)  report pass "$cron_py_tier" "cron jobs have an interpreter that imports what job_run needs: ${cron_py#OK:}" ;;
    NONE:*) report fail "$cron_py_tier" "NO interpreter can run a cron job, so the context tick and every other job crash: ${cron_py#NONE:}" \
                  "$VOICE_INSTALL (it builds ~/.venv-lupin-mcp with requests, which cron-job.sh falls back to)" ;;
    *)     report unknown "$cron_py_tier" "cannot ask $REPO_ROOT/src/scripts/cron-job.sh which interpreter it uses (unreadable, or older than --which-python)" \
                  "from the dev box: src/scripts/lupin-vm.sh deploy" ;;
esac

# B15 — the context tick is running and its last run was clean (row f2ba07b9). It stopped for hours on 5 Dec when a
# reboot removed its log folder, and nothing said so. WARN: a stopped tick stops no deploy. Read-only, so no session
# or person is notified. Skipped when B14 found no interpreter, which already blocks.
if [[ "$cron_py" == OK:* ]]; then
    tick="$( pfv_job_health "${cron_py#OK:}" "$REPO_ROOT" context-tick )"
    case $? in
        0) report pass WARN "context tick is running: ${tick#healthy: }" ;;
        1) report fail WARN "context tick is NOT healthy, so an over-budget session may warn nobody: $tick" \
                      "on the VM read ~/.lupin/logs/context-pressure-tick-fleet.log and 'crontab -l'; just after a boot or resume, re-run after its next slot (every 10 minutes)" ;;
        *) report unknown WARN "cannot tell whether the context tick is running: ${tick#unknown: }" \
                      "check that 'crontab -l' on the VM has the context-tick line, then re-run after its next slot" ;;
    esac
fi

# B11 — the overlay test server (lupin-rest-test on :8000), only when its container exists (row c22e5ec1).
# Absent is a legal state (a VM without the overlay), so it prints a skip line and counts nothing.
# Present, it must answer /health, sit at the tree's head schema, hold its database roles and a tester login that signs in.
OVERLAY_APP="${PREFLIGHT_VM_OVERLAY_APP:-lupin-rest-test}"
OVERLAY_DB="${PREFLIGHT_VM_OVERLAY_DB:-lupin-pgvector-test}"
OVERLAY_PORT="${PREFLIGHT_VM_OVERLAY_PORT:-8000}"
OVERLAY_SECRETS="${PREFLIGHT_VM_OVERLAY_SECRETS:-/etc/lupin/secrets}"
if pfv_overlay_present "$( docker ps -a --format '{{.Names}}' 2>/dev/null || printf '' )" "$OVERLAY_APP"; then
    overlay_up="lupin-vm.sh test-server up   # from the dev box; first-time bring-up: see src/docs/vm-test-server.md"
    ov_code="$( curl -s -o /dev/null -w '%{http_code}' --max-time 20 "http://localhost:$OVERLAY_PORT/health" 2>/dev/null )"
    if [ "$ov_code" = "200" ]; then report pass BLOCK "overlay $OVERLAY_APP /health 200 on :$OVERLAY_PORT"
    else report fail BLOCK "overlay $OVERLAY_APP /health returned '$ov_code' on :$OVERLAY_PORT" "$overlay_up   # then: lupin-vm.sh test-server logs"; fi

    ov_out="$( docker exec "$OVERLAY_APP" python /var/lupin/src/scripts/check_schema_at_head.py 2>&1 )"; ov_rc=$?
    ov_detail="$( printf '%s\n' "$ov_out" | grep -m1 '^DETAIL=' | cut -d= -f2- )"
    case $ov_rc in
        0) report pass BLOCK "overlay DB schema is at the tree's head revision" ;;
        1) report fail BLOCK "overlay SCHEMA DRIFT — ${ov_detail:-see the probe}" "lupin-vm.sh test-server recreate   # main.py migrates to head at startup" ;;
        *) report unknown BLOCK "cannot determine the overlay schema revision — ${ov_detail:-$( printf '%s' "$ov_out" | tr '\n' ' ' | cut -c1-160 )}" \
                         "docker exec $OVERLAY_APP python /var/lupin/src/scripts/check_schema_at_head.py" ;;
    esac

    # --database lupin_db_test: lupin_db_dev is empty on the VM, so an unlimited --check exits 1 on a healthy overlay.
    if ( cd "$REPO_ROOT" && sudo -n env LUPIN_ROOT="$REPO_ROOT" PYTHONPATH=src python3 -m cosa.utils.db_roles \
            --app-pw-file "$OVERLAY_SECRETS/db_app_password" --host-pw-file "$OVERLAY_SECRETS/db_host_password" \
            --test-pw-file "$OVERLAY_SECRETS/db_test_password" \
            --psql "docker exec -i $OVERLAY_DB psql -U lupin_dev -d lupin_db_dev" --check --database lupin_db_test >/dev/null 2>&1 ); then
        report pass BLOCK "overlay database roles and grants read back clean"
    else
        report fail BLOCK "overlay database roles or grants are not clean (db_roles --check)" \
                      "lupin-vm.sh test-server roles --apply, then: lupin-vm.sh test-server roles --grants-only"
    fi

    ov_email="$( pfv_test_login_email "$OVERLAY_SECRETS/test_env.sh" )"
    if [ -z "$ov_email" ]; then
        report unknown WARN "the overlay's tester address could not be read from $OVERLAY_SECRETS/test_env.sh" "lupin-vm.sh push-test-server-secrets"
    else
        # Row 114e469a. Ask sign-in's own checks (check_credentials), not a row count: on 2 Dec 2026 the tester row
        # existed while every pair a person held was refused. No real sign-in, so a failing check cannot lock the account.
        ov_login="$( docker exec "$OVERLAY_APP" bash -c '. /home/rruiz/.lupin/test-env.sh && cd /var/lupin && LUPIN_ROOT=/var/lupin python3 src/scripts/check_test_login.py' 2>/dev/null )"; ov_login_rc=$?
        ov_login="$( printf '%s' "$ov_login" | tail -n 1 )"
        case "$ov_login_rc:$ov_login" in
            0:SIGNS_IN)  report pass BLOCK "the overlay's tester login signs in (sign-in's own checks, address not shown)" ;;
            1:REFUSED*)  report fail BLOCK "the overlay's tester login is refused: ${ov_login#REFUSED }" \
                                       "lupin-vm.sh test-server seed-companions   # copies the tester from :7999; then check its password: lupin-vm.sh push-test-server-secrets" ;;
            *)           report unknown BLOCK "could not check the overlay's tester login (exit $ov_login_rc): ${ov_login:-no answer}" \
                                       "docker exec $OVERLAY_APP bash -c '. /home/rruiz/.lupin/test-env.sh && cd /var/lupin && LUPIN_ROOT=/var/lupin python3 src/scripts/check_test_login.py'" ;;
        esac
    fi

    # Row 23d7026f. The check above signs in with the test-env pair; the kernel's probe reads LUPIN_TEST_EMAIL and
    # LUPIN_TEST_PASSWORD from ~/.bashrc, the pair that stands (row 114e469a). If the two drift apart the check stays
    # green while the probe is refused. Fingerprints only: no value is printed, exported or passed on.
    ov_env_fp="$( pfv_login_pair_fingerprint "$OVERLAY_SECRETS/test_env.sh" LUPIN_TEST_INTERACTIVE_MOCK_JOBS )"
    ov_rc_fp="$( pfv_login_pair_fingerprint "$HOME/.bashrc" LUPIN_TEST )"
    if [ -z "$ov_env_fp" ] || [ -z "$ov_rc_fp" ]; then
        report unknown WARN "could not compare the ~/.bashrc LUPIN_TEST_* pair with the overlay's tester pair (test-env: ${ov_env_fp:+read}${ov_env_fp:-not read}; ~/.bashrc: ${ov_rc_fp:+read}${ov_rc_fp:-not read})" \
                            "export LUPIN_TEST_EMAIL and LUPIN_TEST_PASSWORD in ~/.bashrc, holding the tester pair from $OVERLAY_SECRETS/test_env.sh"
    else
        ov_differs=""
        case "$( pfv_login_pair_match "$ov_env_fp" "$ov_rc_fp" )" in
            SAME)     report pass BLOCK "the ~/.bashrc LUPIN_TEST_* pair is the overlay's tester pair (fingerprints compared, values not shown)" ;;
            EMAIL)    ov_differs="the email differs" ;;
            PASSWORD) ov_differs="the password differs" ;;
            *)        ov_differs="the email and the password differ" ;;
        esac
        if [ -n "${ov_differs:-}" ]; then
            report fail BLOCK "the ~/.bashrc LUPIN_TEST_* pair is not the overlay's tester pair: $ov_differs, so the kernel's probe signs in with a pair this check did not test" \
                              "copy the LUPIN_TEST_INTERACTIVE_MOCK_JOBS_* values from $OVERLAY_SECRETS/test_env.sh onto LUPIN_TEST_EMAIL and LUPIN_TEST_PASSWORD in ~/.bashrc, on the VM itself"
        fi
    fi
else
    printf "[SKIP]  overlay test server %s is not on this host; its checks did not run\n" "$OVERLAY_APP"
fi

# B16 — the host has Node and the checkout's packages (row 65cf5aec, item 8). WARN: it stops one daily job, not the app.
node_state="$( pfv_node_status "$REPO_ROOT" )"
case "$node_state" in
    OK:*)       report pass WARN "Node ${node_state#OK:} is on the host and node_modules holds jscpd" ;;
    UNFILLED:*) report fail WARN "node_modules holds no jscpd, so the duplicate check cannot run" "from the dev box: src/scripts/lupin-vm.sh deploy   # it runs npm ci" ;;
    OLD:*)      report fail WARN "Node ${node_state#OLD:} is too old (20 or newer is needed)" "on this host: $( pfv_node_install_command )" ;;
    *)          report fail WARN "Node is not installed on this host, so the duplicate check cannot run" "on this host: $( pfv_node_install_command )" ;;
esac

# B17 — neither app server has drifted from its compose files (row 65cf5aec, item 5). C1 above sees only a missing
# mount on :7999; this compares source, target, read-only, tmpfs and environment, on :8000 too. WARN: a deploy
# recreates both, and a post-deploy BLOCK would roll a good deploy back on a shell export.
drift_lib="$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" && pwd )/lib/preflight-compose-drift-probe.sh"
if [ -r "$drift_lib" ]; then
# shellcheck source=lib/preflight-compose-drift-probe.sh
source "$drift_lib"
drift_names="$( docker ps -a --format '{{.Names}}' 2>/dev/null || printf '' )"
for drift_app in "$CONTAINER" "${PREFLIGHT_VM_OVERLAY_APP:-lupin-rest-test}"; do
    grep -Fxq "$drift_app" <<< "$drift_names" || continue
    compose_drift_reading "$drift_app"
    case "$DRIFT_STATE" in
        SAME)   report pass WARN "$drift_app matches its compose files" ;;
        MOUNTS) report fail WARN "$drift_app differs from its compose files: $DRIFT_DETAIL" "$DRIFT_RECREATE   # a RESTART will NOT do it" ;;
        ENV)    report fail WARN "$drift_app differs from its compose files in its environment (this shell's exports can cause it): $DRIFT_DETAIL" "$DRIFT_RECREATE" ;;
        *)      report unknown WARN "could not compare $drift_app with its compose files: $DRIFT_DETAIL" ;;
    esac
done
else
    report unknown WARN "the compose drift helper is missing: $drift_lib"
fi

# B18 — every switched-on job of another repo on this host has a crontab line (row 65cf5aec, item 4). Lupin's own
# lines here are checked one by one above, because the registry does not say which of them this host runs. A person
# installs; this only reads. Skipped when B14 found no interpreter, which already blocks.
if [[ "$cron_py" == OK:* ]]; then
    cron_missing="$( pfv_missing_cron_lines "${cron_py#OK:}" "$REPO_ROOT" --other-repos )"
    case $? in
        0) report pass WARN "every switched-on job of another repo here has a crontab line" ;;
        1) cron_names="${cron_missing#missing: }"
           report fail WARN "switched-on jobs with no crontab line: $cron_names" \
                  "a person runs: cd $REPO_ROOT && for job in $cron_names; do PYTHONPATH=src ${cron_py#OK:} -m lupin_mcp.cron_generate --only \$job --install; done" ;;
        *) report unknown WARN "cannot tell which cron lines are missing: ${cron_missing#unknown: }" ;;
    esac
fi

# B19 — the test server holds what Claude Code needs to reach Vertex (row 65cf5aec, item 9). It has no browser login to
# expire. No model is called, so a pass proves configuration, not a working call. WARN: it stops jobs, not the app.
vertex_app="${PREFLIGHT_VM_OVERLAY_APP:-lupin-rest-test}"
if grep -Fxq "$vertex_app" <<< "$( docker ps -a --format '{{.Names}}' 2>/dev/null )"; then
    vertex_state="$( pfv_vertex_status "$vertex_app" )"
    vertex_fix="set it in docker-compose.vm-test-overlay.yml or the host env file, then from the dev box: src/scripts/lupin-vm.sh deploy"
    case "$vertex_state" in
        OK:*)       report pass WARN "$vertex_app has the Vertex settings, credentials from ${vertex_state#OK:} (configuration only: no model call made)" ;;
        MISSING:*)  report fail WARN "$vertex_app lacks ${vertex_state#MISSING:}, so Claude Code jobs there fail" "$vertex_fix" ;;
        UNREADABLE) report fail WARN "in $vertex_app the file GOOGLE_APPLICATION_CREDENTIALS names cannot be read" "$vertex_fix" ;;
        NOCRED)     report fail WARN "$vertex_app has no Google credentials: no GOOGLE_APPLICATION_CREDENTIALS and no metadata service account" \
                           "attach a service account with roles/aiplatform.user to this VM, or mount a key file and set GOOGLE_APPLICATION_CREDENTIALS" ;;
        *)          report unknown WARN "could not read $vertex_app's Vertex settings" "docker ps -a --filter name=$vertex_app" ;;
    esac
fi

# B20 — every crontab line names a job the registry lists (row 935b652a). Two lines kept a job's old name after its
# rename and only logged "no job" for weeks. A person installs; this only reads. Skipped when B14 already blocks.
if [[ "$cron_py" == OK:* ]]; then
    cron_unlisted="$( pfv_unlisted_cron_lines "${cron_py#OK:}" "$REPO_ROOT" )"
    case $? in
        0) report pass WARN "every crontab line names a job in the job list" ;;
        1) report fail WARN "crontab lines name jobs that are not in the job list, so they do nothing: ${cron_unlisted#unlisted: }" \
                  "a person runs: cd $REPO_ROOT && PYTHONPATH=src ${cron_py#OK:} -m lupin_mcp.cron_generate --only <the job's current name> --install; or removes the line with crontab -e" ;;
        *) report unknown WARN "cannot tell whether crontab lines name listed jobs: ${cron_unlisted#unknown: }" ;;
    esac
fi

# B12. Row a863ee87. The deployed tree carries every setting the Lupin kernel requires; the kernel's own checker, from
# its checkout beside this one, decides. Post and full only: in pre the tree is about to change, and `deploy` has
# already sent the incoming commit to the same checker. A checker that is missing or cannot run is a warning.
KERNEL_CHECKOUT="${PREFLIGHT_VM_KERNEL_CHECKOUT:-$( dirname "$REPO_ROOT" )/unified-headless-wrapper}"
KERNEL_CHECKER="src/captures/t15_kernel_settings_for_lupin_files.py"
if [ -f "$KERNEL_CHECKOUT/$KERNEL_CHECKER" ]; then
    kc_out="$( cd "$KERNEL_CHECKOUT" && python3 "$KERNEL_CHECKER" --check --lupin "$REPO_ROOT" --block "Lupin: Testing" 2>&1 )"; kc_rc=$?
    # A crash exits 1 too, so the verdict reads the checker's own count line as well as its code (Sam's review).
    case "$( pfv_kernel_check_verdict "$kc_rc" "$kc_out" )" in
        CLEAN) report pass BLOCK "the deployed settings carry every key the Lupin kernel requires (its checker: $( printf '%s\n' "$kc_out" | tail -n 1 ))" ;;
        SUSPENDED) printf '%s\n' "$kc_out" | grep '^suspended:' | sed 's/^/        /'
           report fail WARN "the Lupin kernel's settings check is suspended, and $( grep -c '^suspended:' <<< "$kc_out" ) finding(s) above would be faults without that" \
                            "nothing is refused now; add the settings before the kernel turns its check back on" ;;
        FAULT) printf '%s\n' "$kc_out" | grep '^fault' | sed 's/^/        /'
           report fail BLOCK "the deployed settings lack a key the Lupin kernel requires (faults above); the kernel will refuse to start" \
                             "add the key to src/conf/lupin-app.ini and the splainer, commit, and deploy; lupin-vm.sh kernel-settings-check checks a commit first" ;;
        *) report unknown WARN "the Lupin kernel's settings checker could not run, or gave no fault count (exit $kc_rc)" \
                               "cd $KERNEL_CHECKOUT && python3 $KERNEL_CHECKER --check --lupin $REPO_ROOT --block 'Lupin: Testing'" ;;
    esac
else
    printf "[SKIP]  no Lupin kernel checker at %s; the kernel's settings were not checked\n" "$KERNEL_CHECKOUT/$KERNEL_CHECKER"
fi
else note_skip B; fi

# ══════════════════════════════════════════════════════════════════════════
# LAYER C — compose / container
# ══════════════════════════════════════════════════════════════════════════
if layer_runs C; then
say_head "C. Compose / container"

if ! command -v docker >/dev/null 2>&1; then
    report unknown BLOCK "docker not reachable" "check the docker daemon"
elif running_names="$( docker ps --filter "name=^${CONTAINER}$" --format '{{.Names}}' 2>/dev/null )"; ! grep -qx "$CONTAINER" <<< "$running_names"; then
    report fail BLOCK "container '$CONTAINER' is not running" \
                  "sudo docker compose -f $COMPOSE_FILE --env-file $REPO_ROOT/cloud-gpu.env up -d --no-deps $SERVICE"
else
    report pass BLOCK "container '$CONTAINER' is running"

    running_mounts="$( docker inspect "$CONTAINER" --format '{{range .Mounts}}{{.Destination}}{{"\n"}}{{end}}' 2>/dev/null )"

    # C1 — a container's MOUNT TABLE is fixed at CREATION. `docker restart` reuses it,
    #      so a compose edit is invisible to a restarted container. Only a recreate reads
    #      the new file. This has bitten twice on this VM (07-24 sessions bind, 07-25 doc viewer).
    if [ -r "$COMPOSE_FILE" ] && command -v python3 >/dev/null 2>&1; then
        declared="$( python3 - "$COMPOSE_FILE" <<'PY' 2>/dev/null
import sys, yaml
d = yaml.safe_load( open( sys.argv[1] ) )
svc = d["services"].get("lupin-rest") or {}
for v in svc.get("volumes") or []:
    if isinstance(v, dict):
        t = v.get("target")
    else:
        p = str(v).split(":")
        t = p[1] if len(p) >= 2 else None
    if t: print(t)
PY
)"
        missing="$( pfv_diff_mount_sets "$declared" "$running_mounts" )"; rc=$?
        [ $rc -eq 0 ] \
            && report pass BLOCK "running mount set covers every compose-declared mount" \
            || report fail BLOCK "compose declares mounts the RUNNING container lacks: $( printf '%s' "$missing" | tr '\n' ' ' )" \
                          "sudo docker compose -f $COMPOSE_FILE --env-file $REPO_ROOT/cloud-gpu.env up -d --no-deps --force-recreate $SERVICE   # a RESTART will NOT do it"
    else
        report unknown WARN "cannot parse $COMPOSE_FILE (need python3 + pyyaml)" "pip install pyyaml"
    fi

    # C2 — an absence means TWO things and only one of them is loud.
    #      path absent  => the registry WARNs and skips.                        LOUD
    #      path present but EMPTY => it registers the scope and 404s everything. SILENT.
    #      An auto-created empty dir converts the first into the second, which is
    #      the entire reason `create_host_path: false` is in the compose file.
    empty_mounts=""
    while IFS= read -r m; do
        [ -n "$m" ] || continue
        case "$m" in /var/external-projects/*) ;; *) continue ;; esac
        if [ -z "$( docker exec "$CONTAINER" sh -c "ls -A '$m' 2>/dev/null | head -1" 2>/dev/null )" ]; then
            empty_mounts="$empty_mounts $m"
        fi
    done <<< "$running_mounts"
    [ -z "$empty_mounts" ] \
        && report pass BLOCK "every external-scope mount is present AND non-empty" \
        || report fail BLOCK "mounted but EMPTY (registers the scope, then 404s every file — silent):$empty_mounts" \
                      "verify the host path exists and is non-empty, then recreate the container"

    # C3 — the claude-creds VOLUME mounts over the whole .claude dir and SHADOWS the
    #      host's sessions bind unless both are present. That shadowing was persona-404.
    has_creds=false; has_sessions=false
    grep -qx "/home/rruiz/.claude" <<< "$running_mounts"          && has_creds=true
    grep -qx "/home/rruiz/.claude/lupin-sessions" <<< "$running_mounts" && has_sessions=true
    if [ "$has_creds" = true ] && [ "$has_sessions" = true ]; then
        report pass BLOCK "both CC mounts present (creds volume + sessions bind)"
    else
        report fail BLOCK "CC mounts incomplete (creds=$has_creds sessions=$has_sessions) — the volume SHADOWS the bind" \
                      "add the long-form sessions bind with create_host_path:false, then --force-recreate"
    fi

    # C4 — container uid + the bridge gid it must join.
    cuid="$( docker exec "$CONTAINER" id -u 2>/dev/null || printf '' )"
    [ "$cuid" = "1001" ] \
        && report pass BLOCK "container runs as uid 1001" \
        || report unknown BLOCK "container uid is '$cuid', expected 1001" "check the image's USER directive"
    if [ -n "${LUPIN_BRIDGE_GID:-}" ]; then
        container_gids="$( docker exec "$CONTAINER" id -G 2>/dev/null | tr ' ' '\n' )"
        grep -qx "$LUPIN_BRIDGE_GID" <<< "$container_gids" \
            && report pass BLOCK "container joined bridge gid $LUPIN_BRIDGE_GID" \
            || report fail BLOCK "container is NOT in bridge gid $LUPIN_BRIDGE_GID — it cannot read host-written bridges" \
                          "add group_add: [\"\${LUPIN_BRIDGE_GID}\"] to the compose service, then --force-recreate"
    fi

    # C4b — LUPIN_ENV and the INI block must name the SAME environment (R4).
    #       Two knobs with similar names, set side by side in every compose file,
    #       choosing COUPLED facts: LUPIN_ENV picks the DATABASE ("never inferred",
    #       per cloud-test.yml's own comment), config_block_id picks the INI BLOCK.
    #       Nothing compared them until now, and a disagreement crashes nothing —
    #       it just runs testing config against the development database, or the
    #       reverse. Read from the RUNNING container, not the compose file: a
    #       --force-recreate with a stale env-file, or a hand-started container,
    #       diverges from the file that is supposed to describe it.
    c_env="$( docker exec "$CONTAINER" sh -c 'printf %s "${LUPIN_ENV:-}"' 2>/dev/null || printf '' )"
    c_args="$( docker exec "$CONTAINER" sh -c 'printf %s "${LUPIN_CONFIG_MGR_CLI_ARGS:-}"' 2>/dev/null || printf '' )"
    c_block="$( pfv_config_block_id "$c_args" )" || c_block=""
    pfv_env_block_agree "$c_env" "$c_block"; rc=$?
    case $rc in
        0) report pass BLOCK "LUPIN_ENV='$c_env' agrees with config_block_id='$c_block'" ;;
        1) report fail BLOCK "LUPIN_ENV='$c_env' DISAGREES with config_block_id='$c_block' — the app reads one environment's config while addressing another's database" \
                      "make them agree in $COMPOSE_FILE, then: up -d --no-deps --force-recreate $SERVICE   # a RESTART will NOT re-read the environment" ;;
        2) report unknown BLOCK "cannot compare LUPIN_ENV='$c_env' with config_block_id='$c_block' — one is empty or the block id lacks the 'Lupin:+' prefix" \
                      "check the environment: block for LUPIN_ENV and LUPIN_CONFIG_MGR_CLI_ARGS in $COMPOSE_FILE" ;;
    esac

    # C6 — EVERY surface=CONTAINER contract row, asserted INSIDE the container.
    #      This is the delegation A1's comment has been promising (row b5ca8fd5).
    #      Before this, layer C hand-coded four vars — LUPIN_ENV + LUPIN_CONFIG_MGR_CLI_ARGS
    #      (C4b), LUPIN_BRIDGE_GID (C4), CLOUD_SQL_CONNECTION_NAME (C5) — and the other
    #      seven CONTAINER rows were declared-and-unasserted while reading as covered.
    #
    #      THE TIER IS DERIVED FROM THE COMPOSE FILE, NOT DECLARED IN THE CONTRACT
    #      (Mr. Radio's ruling, 2026-07-27). The contract has ONE requirement column
    #      and the venues genuinely disagree — LUPIN_MODEL_SERVER_URL is `:?` on
    #      cloud-gpu, `:-default` locally, and a hardcoded literal on cloud-test. A
    #      per-venue column would be a SECOND authority for a fact compose already
    #      states; the interpolation regime IS the requirement, declared where the
    #      venue is defined. So we read it, and we COMPARE it against the contract —
    #      which is the comparator those two authorities never had.
    #
    #      NO NEW ABORT SURFACE: a `${VAR:?}` that is unset already aborts
    #      `docker compose up`. Asserting it BLOCK here moves that existing failure
    #      earlier and gives it a name, rather than discovering it after
    #      `docker rm -f` has already taken the container down.
    if [ -r "$CONTRACT" ]; then
        c6_checked=0
        while IFS= read -r row; do
            [ -n "$row" ] || continue
            cname="$(    pfv_contract_field "$row" 1 )" || continue
            csurface="$( pfv_contract_field "$row" 2 )"
            cwriter="$(  pfv_contract_field "$row" 3 )"
            cshape="$(   pfv_contract_field "$row" 4 )"
            creq="$(     pfv_contract_field "$row" 5 )"
            case "$csurface" in CONTAINER|COMPOSE) ;; *) continue ;; esac
            c6_checked=$(( c6_checked + 1 ))

            regime="$( pfv_compose_var_regime "$COMPOSE_FILE" "$cname" )"
            derived="$( pfv_regime_requirement "$regime" )"

            # ── COMPOSE surface ──────────────────────────────────────────────
            # The value shapes the container at CREATE (group_add, mount source)
            # and is never injected into it, so `docker exec printenv` asks a
            # question that can only ever answer UNSET. Asserting it there is how
            # LUPIN_BRIDGE_GID and LUPIN_HOST_SESSIONS_DIR blocked a deploy on
            # 2026-08-04 while both were correctly set in cloud-gpu.env.
            #
            # This is NOT a skip. The witness is compose's own regime: `${VAR:?}`
            # ABORTS `up` when unset, so a container that is running is proof the
            # value was supplied. That is why C1's "container is running" check is
            # a genuine precondition here and not decoration — if the container is
            # NOT up, we have no witness and must say so rather than pass.
            if [ "$csurface" = "COMPOSE" ]; then
                case "$regime" in
                    REQUIRED)
                        # THE WITNESS IS THE ENV FILE, NOT THE RUNNING CONTAINER. A container
                        # that is up only proves what it was CREATED with; one that predates a
                        # newly-required key stays up and says nothing about it. So read the
                        # line itself, the way C5 reads CLOUD_SQL_CONNECTION_NAME: the file is
                        # mode 600 and owned by the container user, so a plain grep by the SSH
                        # user reads nothing, and `sudo -n grep` is the reader. Anchored, so a
                        # commented-out line does not count; the last assignment wins.
                        cfile="$( basename "$ENV_FILE" )"
                        if cline="$( sudo -n grep -E "^${cname}=" "$ENV_FILE" 2>/dev/null )" \
                           || cline="$( grep -E "^${cname}=" "$ENV_FILE" 2>/dev/null )"; then
                            cval="$( printf '%s\n' "$cline" | tail -1 | cut -d= -f2- )"
                            if [ -n "$cval" ]; then
                                report pass BLOCK "$cname supplied by $cfile, which the next container create reads   [surface: COMPOSE]"
                            else
                                report fail BLOCK "$cname is declared EMPTY in $cfile, which \${VAR:?} rejects exactly as it rejects unset   [surface: COMPOSE]" \
                                              "set $cname in $cfile (contract writer: $cwriter)"
                            fi
                        elif [ -r "$ENV_FILE" ] || sudo -n test -r "$ENV_FILE" 2>/dev/null; then
                            report fail BLOCK "$cname is absent from $cfile; the next container create aborts on \${VAR:?}   [surface: COMPOSE]" \
                                          "set $cname in $cfile (contract writer: $cwriter)"
                        else
                            report unknown BLOCK "$cname: $cfile could not be read, so nothing here can say whether the next container create is supplied   [surface: COMPOSE]" \
                                          "make $cfile readable to the preflight (sudo -n), then re-run"
                        fi ;;
                    ABSENT)
                        report fail WARN "$cname declared surface=COMPOSE but $( basename "$COMPOSE_FILE" ) never references it" \
                                      "add the interpolation to $( basename "$COMPOSE_FILE" ), or correct its surface in env-contract.tsv" ;;
                    DEFAULTED)
                        # ${VAR:-d} cannot abort a container create, so a contract row marked
                        # OPTIONAL leaves nothing here to supply and nothing to assert (measured
                        # 2026-10-28: LUPIN_VERTEX_REGION blocked a post-deploy preflight). A row
                        # the contract calls required is a different case, and falls to the arm
                        # below: the two files disagree and neither can say which is right.
                        if [ "$creq" = "OPTIONAL" ]; then
                            report pass BLOCK "$cname is defaulted by $( basename "$COMPOSE_FILE" ) and optional in the contract, so its absence cannot abort a container create   [surface: COMPOSE]"
                            continue
                        fi
                        report unknown BLOCK "$cname is surface=COMPOSE but $( basename "$COMPOSE_FILE" ) treats it as $regime, not \${VAR:?} — a running container is NOT evidence it was supplied" \
                                      "either interpolate it \${VAR:?} so absence aborts \`up\`, or correct its surface in env-contract.tsv" ;;
                    *)
                        # LITERAL/BARE/CONFLICT/UNKNOWN: compose tolerates an
                        # unset value, so a running container proves NOTHING about it.
                        # Never launder that into a pass.
                        report unknown BLOCK "$cname is surface=COMPOSE but $( basename "$COMPOSE_FILE" ) treats it as $regime, not \${VAR:?} — a running container is NOT evidence it was supplied" \
                                      "either interpolate it \${VAR:?} so absence aborts \`up\`, or correct its surface in env-contract.tsv" ;;
                esac
                continue
            fi

            case "$regime" in
                ABSENT)
                    # The contract says this venue supplies the var; the venue's own
                    # compose file never mentions it. Reported, not skipped — a
                    # silent skip is how a contract row drifts out of every venue and
                    # still reads as covered.
                    report fail WARN "$cname declared surface=CONTAINER but $( basename "$COMPOSE_FILE" ) never references it" \
                                  "add it to the compose environment: block, or correct its surface in env-contract.tsv"
                    continue ;;
                CONFLICT|UNKNOWN)
                    report unknown BLOCK "$cname: cannot read a requirement from $( basename "$COMPOSE_FILE" ) (regime=$regime)" \
                                  "inspect how $cname is interpolated there; CONFLICT means two different operators in one file, UNKNOWN means a form this reader does not enumerate"
                    continue ;;
            esac

            # LITERAL: compose pins the value outright, so the container MUST carry
            # it — its absence means this container was not built from this file.
            ctier="BLOCK"
            [ "$derived" = "OPTIONAL" ] && ctier="WARN"

            # THE WITNESS IS /proc/1/environ, NOT `docker exec printenv` — which is the
            # rule env-contract.tsv's own JWT_SECRET_KEY row states, and which this check
            # was breaking while reading that very file. printenv derives a fresh
            # environment from the container's CONFIG, so it cannot see an entrypoint that
            # sources an env file over the top: a value that IS in the running process
            # reads as UNSET and C6 blocks a deploy over it.
            #
            # The NUL→newline conversion runs INSIDE the container because bash command
            # substitution silently DROPS NUL bytes — read raw, the whole environ arrives
            # as one run-together line and nothing ever matches.
            #
            # printenv survives as a FALLBACK for a container with no shell or no readable
            # /proc/1 (a distroless image, an app that is not PID 1). It is named in the
            # output when it is used, because a weaker witness must not pass as the strong
            # one. Both distinguish UNSET (non-zero) from set-but-empty (zero, empty
            # stdout); `sh -c 'printf %s "$VAR"'` collapses the two and they have different
            # remedies.
            cset=false; cvalue=""; cwitness="/proc/1/environ"
            if cenviron="$( docker exec "$CONTAINER" sh -c "tr '\\0' '\\n' < /proc/1/environ" 2>/dev/null )" \
               && [ -n "$cenviron" ]; then
                if cvalue="$( pfv_environ_lookup "$cname" <<< "$cenviron" )"; then cset=true; fi
            else
                cwitness="docker exec printenv (WEAKER — cannot see an entrypoint-sourced env file)"
                if cvalue="$( docker exec "$CONTAINER" printenv "$cname" 2>/dev/null )"; then
                    cset=true
                else
                    cvalue=""
                fi
            fi

            if [ "$cset" != true ]; then
                # ── BOOTSTRAP EXEMPTION (row e7048496) ───────────────────────────
                # An environment variable can only enter a container at CREATE. Blocking
                # PRE because the RUNNING container lacks a newly-REQUIRED var makes the
                # deploy unpassable: the only thing that can supply it is the
                # `up -d --force-recreate` that PRE just blocked. Measured live on
                # lupin-host-test 2026-08-24 — the operator's only way out was
                # LUPIN_SKIP_PREFLIGHT=1, which disables all 50 other assertions to clear
                # one false blocker.
                #
                # So look at the env file the imminent recreate will read. Present there
                # with a non-empty value => the property will be true a minute from now;
                # that is a WARN naming what is about to satisfy it, not a block.
                #
                # ⚠️ SCOPED TO PHASE PRE, DELIBERATELY. In POST the recreate has ALREADY
                # happened, so "will be satisfied by the imminent recreate" is false — and
                # a var present in the env file yet absent from a just-created container is
                # a WORSE finding than a plain miss, not a lesser one. POST keeps blocking.
                pfv_env_file_supplies "$ENV_FILE" "$cname"; efrc=$?
                if [ "$PHASE" = "pre" ] && [ "$efrc" -eq 0 ]; then
                    report fail WARN "$cname is UNSET in the running container but IS supplied by $( basename "$ENV_FILE" ) — a var can only enter a container at CREATE, so the imminent recreate will satisfy it   [witness: $cwitness]" \
                                  "no action needed before deploying; re-assert it after with: src/scripts/preflight-vm.sh --phase post"
                else
                    case $efrc in
                        0) efnote="it IS in $( basename "$ENV_FILE" ), so a recreate should have injected it — that it did not is the finding" ;;
                        1) efnote="$( basename "$ENV_FILE" ) declares it EMPTY, which \${VAR:?} rejects exactly as it rejects unset" ;;
                        2) efnote="and it is absent from $( basename "$ENV_FILE" ) too" ;;
                        *) efnote="and $( basename "$ENV_FILE" ) could not be read, so nothing here can say whether a recreate would supply it" ;;
                    esac
                    report unknown "$ctier" "$cname is UNSET in the container (compose regime: $regime) — $efnote   [witness: $cwitness]" \
                                  "set $cname in $( basename "$ENV_FILE" ) for this venue, then: docker compose -f $( basename "$COMPOSE_FILE" ) --env-file $( basename "$ENV_FILE" ) up -d --no-deps --force-recreate $SERVICE   # a RESTART will NOT re-read the environment"
                fi
            else
                pfv_shape_matches "$cvalue" "$cshape" "$VM_PREFIX"; crc=$?
                case $crc in
                    0) report pass "$ctier" "$cname set in container, matches $cshape   [compose: $regime]" ;;
                    1) # NEVER echo the value for a SECRET — a preflight is run
                       # precisely when someone is confused, i.e. when they are most
                       # likely to paste its output somewhere.
                       shown="'$cvalue'"
                       [ "$cshape" = "SECRET" ] && shown="$( pfv_secret_fingerprint "$cvalue" )"
                       report fail "$ctier" "$cname = $shown in container does NOT match shape $cshape" \
                                   "correct $cname for this venue in $( basename "$COMPOSE_FILE" ) or its env-file" ;;
                    2) report unknown "$ctier" "$cname is set but EMPTY in the container (compose regime: $regime)" \
                                   "an empty value is a DIFFERENT failure from unset; check the env-file that supplies it" ;;
                esac
            fi

            # THE COMPARATOR — the half that pays for deriving. Two authorities now
            # exist (the contract column and the compose regime) and this is the only
            # thing looking at both. Silent disagreement is what made a5255712's
            # coverage green while nothing asserted the rows.
            pfv_requirement_agrees "$creq" "$derived"; arc=$?
            case $arc in
                0) : ;;   # agreement is the expected case; do not add a line per var
                1) report fail WARN "$cname: env-contract.tsv says '$creq' but $( basename "$COMPOSE_FILE" ) treats it as $derived (regime=$regime)" \
                              "reconcile them — the compose file is the venue's own declaration; the contract column is venue-independent and may need OPTIONAL_UNLESS or a note" ;;
                2) : ;;   # LITERAL/ABSENT/UNKNOWN already reported above; not repeated
            esac
        done < <( pfv_parse_manifest "$CONTRACT" )
        [ "$c6_checked" -gt 0 ] \
            || report unknown BLOCK "no surface=CONTAINER or COMPOSE rows found in the contract — C6 asserted nothing" \
                          "check $CONTRACT is the file you think it is"
    else
        report unknown BLOCK "env contract unreadable at $CONTRACT — C6 asserted NOTHING" "deploy the repo to the VM"
    fi

    # C7 — IS THE DATABASE SCHEMA AT THE CHECKED-OUT TREE'S HEAD? (row 4aa2b9d5)
    #      main.py migrates to head at startup, which closes the code-newer-than-schema
    #      window BY CONSTRUCTION — for any path that goes through startup.
    #      `lupin-vm.sh push-bundle --checkout` does NOT. Moving code without bouncing
    #      the servers is the entire point of that verb, so it is precisely a path that
    #      lands new code on a box while skipping the startup migrate. Post-checkout a
    #      VM can run code that SELECTs a column its database does not have — María's
    #      instance: commit 9fbb6258 selects body_changed_ts (migration 38e025169a73),
    #      which on a pre-migration schema is a 500 on EVERY task query.
    #
    #      Before this check, preflight had 31 assertions across 5 layers and NOT ONE
    #      looked at the schema. A box could pass every one green while running two
    #      migrations behind, and the green would be honest about all it asserted.
    #
    #      ⚠️ PHASE-AWARE TIER, deliberately. In `pre` under `deploy`, the deploy that
    #      follows RESTARTS the app, and the restart migrates — so blocking here would
    #      abort the very thing that fixes the condition. Reported, not blocking. In
    #      `post` (and standalone `full`) drift means the migration did NOT take, and
    #      that is blocking.
    #      Runs INSIDE the container: that is where the venv, the app package and DB
    #      reachability live. It therefore inherits layer C's running-container
    #      precondition — and a container that cannot answer is CANNOT-DETERMINE, which
    #      is NOT the same as drift and does NOT get drift's remedy.
    schema_tier="BLOCK"; [ "$PHASE" = "pre" ] && schema_tier="WARN"
    schema_probe="$REPO_ROOT/src/scripts/check_schema_at_head.py"
    if [ ! -r "$schema_probe" ]; then
        report unknown "$schema_tier" "schema probe missing at $schema_probe" \
                      "deploy the repo to the VM (the probe ships with it)"
    else
        # The probe's own three outcomes are preserved end to end; collapsing them
        # here would undo the reason it has three.
        schema_out="$( docker exec "$CONTAINER" python /var/lupin/src/scripts/check_schema_at_head.py 2>&1 )"
        schema_rc=$?
        schema_head="$(  printf '%s\n' "$schema_out" | grep -m1 '^HEAD_IN_TREE='  | cut -d= -f2- )"
        schema_cur="$(   printf '%s\n' "$schema_out" | grep -m1 '^CURRENT_IN_DB=' | cut -d= -f2- )"
        schema_detail="$( printf '%s\n' "$schema_out" | grep -m1 '^DETAIL='       | cut -d= -f2- )"
        case $schema_rc in
            0) report pass "$schema_tier" "DB schema is at the tree's head revision ($schema_head)" ;;
            1) report fail "$schema_tier" "SCHEMA DRIFT — ${schema_detail:-db=$schema_cur tree=$schema_head}" \
                          "restart the app container so main.py migrates to head: sudo docker compose -f $COMPOSE_FILE --env-file $REPO_ROOT/cloud-gpu.env up -d --no-deps --force-recreate $SERVICE" ;;
            *) report unknown "$schema_tier" "cannot determine schema revision — ${schema_detail:-$( printf '%s' "$schema_out" | tr '\n' ' ' | cut -c1-160 )}" \
                          "this is NOT drift and does not take drift's remedy — the question could not be answered; check the container is up and the DB reachable: docker exec $CONTAINER python /var/lupin/src/scripts/check_schema_at_head.py" ;;
        esac
    fi

    # C8 — DO THE ORM MODELS AND THE LIVE DATABASE AGREE ABOUT COLUMNS? (row 3eb6dc41)
    #      `check_schema_parity.py` has been in the tree since 2026-05-29 with tests,
    #      a green suite, and NO CALLER. Its own docstring said it existed to "gate a
    #      deploy / CI step"; nothing ever invoked it. A check that exists and never
    #      runs is the same defect as a check that runs and cannot fail — worse, in
    #      fact, because the green unit suite is exactly what made it read as live.
    #
    #      NOT REDUNDANT WITH C7, and neither subsumes the other:
    #        C7 at_head : "has every migration in this tree been run?"  — the CAUSE
    #        C8 parity  : "do the models and the DB agree on columns?"  — the SYMPTOM
    #      A migration touching only an index, a constraint or a column TYPE moves the
    #      revision without changing the column set (C7 catches it, C8 reads clean); a
    #      HAND-EDITED database sits exactly at head with drifted columns (C8 catches
    #      it, C7 reads clean). The `is_protected` bug — a model column with no
    #      migration behind it — is C8's class, and it broke user-seeding in the cloud.
    #
    #      ⚠️ THE PROBE HAD TO BE FIXED BEFORE IT COULD BE WIRED. It shipped with two
    #      exit codes; an unreachable database raised out of main and CPython exited 1,
    #      byte-identical to DRIFT (measured 2026-07-27). Wiring it as-found would have
    #      printed drift's remedy — "run a migration" — at an operator whose database
    #      was merely unreachable. It now has C7's three outcomes, and the three are
    #      preserved end to end here for the same reason C7 preserves its own.
    #
    #      Tier matches C7 exactly: WARN in `pre` (the deploy that follows restarts the
    #      app, and startup migrates — blocking here would abort the thing that fixes
    #      the condition), BLOCK in `post`/`full` (there, drift means it did NOT take).
    #      Its own tier variable, deliberately: reusing C7's would couple this check's
    #      severity to that block's ordering, and a reorder would break it silently.
    parity_tier="BLOCK"; [ "$PHASE" = "pre" ] && parity_tier="WARN"
    parity_probe="$REPO_ROOT/src/scripts/check_schema_parity.py"
    if [ ! -r "$parity_probe" ]; then
        report unknown "$parity_tier" "parity probe missing at $parity_probe" \
                      "deploy the repo to the VM (the probe ships with it)"
    else
        parity_out="$( docker exec "$CONTAINER" python /var/lupin/src/scripts/check_schema_parity.py 2>&1 )"
        parity_rc=$?
        parity_detail="$( printf '%s\n' "$parity_out" | grep -m1 '^DETAIL=' | cut -d= -f2- )"
        case $parity_rc in
            0) report pass "$parity_tier" "model/DB schema parity: every model table matches the live database" ;;
            1) report fail "$parity_tier" "SCHEMA PARITY DRIFT — ${parity_detail:-model and live DB disagree about columns}" \
                          "read the full report: docker exec $CONTAINER python /var/lupin/src/scripts/check_schema_parity.py   # a model-only column needs a MIGRATION, not a restart" ;;
            *) report unknown "$parity_tier" "cannot determine schema parity — ${parity_detail:-$( printf '%s' "$parity_out" | tr '\n' ' ' | cut -c1-160 )}" \
                          "this is NOT drift and does not take drift's remedy — the question could not be answered; check the container is up and the DB reachable: docker exec $CONTAINER python /var/lupin/src/scripts/check_schema_parity.py" ;;
        esac
    fi

    # C5 — THE ALARM MUST NOT BE GATED ON THE HEALTHY VALUE.
    #      The Cloud SQL proxy healthcheck probes :9090 and never touches the socket
    #      it exists to publish. On 2026-07-26 it reported "Up 35 hours (healthy)" for
    #      the entire outage, while socket-init had DELETED the socket out from under it.
    #      So: probe the ARTIFACT, not the provider's self-report.
    conn="${CLOUD_SQL_CONNECTION_NAME:-}"
    if [ -z "$conn" ] && [ -e "$REPO_ROOT/cloud-gpu.env" ]; then
        # sudo: cloud-gpu.env is mode 600 / uid 1001, so a plain grep by the SSH user
        # reads NOTHING and the socket check reports a false UNKNOWN — measured on the
        # first live run. `sudo docker compose` reads it the same way for the same reason.
        conn="$( sudo -n grep -E '^CLOUD_SQL_CONNECTION_NAME=' "$REPO_ROOT/cloud-gpu.env" 2>/dev/null | head -1 | cut -d= -f2- )"
    fi
    if [ -z "$conn" ]; then
        report unknown BLOCK "CLOUD_SQL_CONNECTION_NAME unknown — cannot locate the socket" \
                      "set it in cloud-gpu.env"
    elif docker exec "$CONTAINER" sh -c "test -S '/cloudsql/$conn/.s.PGSQL.5432'" 2>/dev/null; then
        report pass BLOCK "Cloud SQL socket exists and IS a socket"
    else
        report fail BLOCK "Cloud SQL socket /cloudsql/$conn/.s.PGSQL.5432 is absent or not a socket (the proxy may still report 'healthy' — bug 70794d58)" \
                      "sudo docker compose -f $COMPOSE_FILE --env-file $REPO_ROOT/cloud-gpu.env restart cloud-sql-proxy && ... up -d --no-deps --force-recreate $SERVICE"
    fi
    # C9 — the flow-ratio override file exists (row 31344c5f). WARN, not block: the
    #      VALUES are the operator's call, so this only reports whether an override is
    #      in force and what it says. Absent ⇒ the shipped defaults (24h / 1.0) apply
    #      instead of the ruled 24h / 2.0. The dir comes from the container's own env.
    fr_dir="$( docker exec "$CONTAINER" sh -c 'printf %s "${LUPIN_FLOW_RATIO_DIR:-}"' 2>/dev/null || printf '' )"
    if [ -z "$fr_dir" ]; then
        report fail WARN "LUPIN_FLOW_RATIO_DIR is unset in $CONTAINER — flow-ratio overrides cannot be read from anywhere" \
                      "add LUPIN_FLOW_RATIO_DIR: /var/lupin/flow-ratio to the compose environment, then up -d --no-deps --force-recreate $SERVICE"
    else
        fr_body="$( docker exec "$CONTAINER" cat "$fr_dir/flow-ratio-settings.json" 2>/dev/null )"; fr_rc=$?
        if [ $fr_rc -eq 0 ] && [ -n "$fr_body" ]; then
            fr_found="$( printf '%s' "$fr_body" | tr -d '\n' | tr -s ' ' )"
            fr_why="$( pfv_flow_ratio_status "$fr_body" )"; fr_status=$?
            if [ $fr_status -eq 0 ]; then
                report pass WARN "flow-ratio override present at $fr_dir/flow-ratio-settings.json and holds the ruled ${PFV_FLOW_RATIO_WINDOW_HOURS}h / ${PFV_FLOW_RATIO_ALLOW_BELOW}: $fr_found"
            else
                report fail WARN "flow-ratio override at $fr_dir/flow-ratio-settings.json is NOT the ruled ${PFV_FLOW_RATIO_WINDOW_HOURS}h / ${PFV_FLOW_RATIO_ALLOW_BELOW} (found: $fr_why)" \
                              "docker exec -w /var/lupin $CONTAINER python -c \"import cosa.rest.flow_ratio_settings as f; f.set_overrides( window_hours=${PFV_FLOW_RATIO_WINDOW_HOURS}, allow_below=${PFV_FLOW_RATIO_ALLOW_BELOW} )\"   # ruled 2026-09-30 (row 08691779)"
            fi
        else
            report fail WARN "no flow-ratio override at $fr_dir/flow-ratio-settings.json — shipped defaults (24h / 1.0) apply, not the ruled 24h / 2.0" \
                          "docker exec -w /var/lupin $CONTAINER python -c \"import cosa.rest.flow_ratio_settings as f; f.set_overrides( window_hours=<H>, allow_below=<R> )\"   # values are the operator's call"
        fi
    fi

    # C10 — git inside the container must trust every external-project mount. The
    #       container runs as uid 1001 while the host owner differs, so git answers
    #       "dubious ownership" and receipt commits read as "not found" (row 31344c5f).
    #       Population = the LIVE mount table, never a hand list.
    #       Two populations: every external mount (what docker inspect lists), and the
    #       git-backed subset of it (what git can be asked about). The report names both,
    #       because a mount with no .git (planning-is-prompting) is in the first only.
    unsafe_mounts=""; ext_seen=0; ext_total=0; not_git=""
    while IFS= read -r m; do
        [ -n "$m" ] || continue
        case "$m" in /var/external-projects/*) ;; *) continue ;; esac
        ext_total=$(( ext_total + 1 ))
        [ -n "$( docker exec "$CONTAINER" sh -c "ls -A '$m/.git' 2>/dev/null | head -1" 2>/dev/null )" ] || { not_git="$not_git $m"; continue; }
        ext_seen=$(( ext_seen + 1 ))
        docker exec "$CONTAINER" git -C "$m" rev-parse HEAD >/dev/null 2>&1 || unsafe_mounts="$unsafe_mounts $m"
    done <<< "$running_mounts"
    if [ "$ext_seen" -eq 0 ]; then
        report unknown WARN "no git-backed /var/external-projects mount found to test safe.directory against" \
                      "check the external-project binds in $COMPOSE_FILE"
    elif [ -z "$unsafe_mounts" ]; then
        if [ -z "$not_git" ]; then
            report pass BLOCK "git rev-parse HEAD succeeds inside $CONTAINER for all $ext_seen external-project mounts"
        else
            report pass BLOCK "git rev-parse HEAD succeeds inside $CONTAINER for all $ext_seen git-backed external-project mounts ($ext_total external mounts in all; not git-backed:$not_git)"
        fi
    else
        report fail BLOCK "git refuses these mounts inside $CONTAINER (dubious ownership):$unsafe_mounts" \
                      "durable: add GIT_CONFIG_COUNT / GIT_CONFIG_KEY_n=safe.directory / GIT_CONFIG_VALUE_n=<mount> per mount to the lupin-rest environment in $COMPOSE_FILE, then up -d --no-deps --force-recreate $SERVICE   # a RESTART will NOT re-read env"
    fi

    # C11 — every project actually WORKED on this VM has a roster line. "Worked" is
    #       derived, not listed: an external mount whose host path has a Claude Code
    #       project dir under ~/.claude/projects. WARN: a missing line leaves that
    #       project without a declared manager (A9 blocks the no-line-at-all case).
    CC_PROJECTS_DIR="${PREFLIGHT_VM_CC_PROJECTS:-$HOME/.claude/projects}"
    no_roster=""; worked=0
    while IFS=$'\t' read -r src dst; do
        case "$dst" in /var/external-projects/*) ;; *) continue ;; esac
        [ -d "$CC_PROJECTS_DIR/$( pfv_cc_project_dirname "$src" )" ] || continue
        worked=$(( worked + 1 ))
        key="$( pfv_roster_project_key "$( basename "$dst" )" )"
        pfv_roster_declares "$FLEET_ROSTER" "$key" || no_roster="$no_roster COSA_VOICE_MANAGERS__$key"
    done < <( docker inspect "$CONTAINER" --format '{{range .Mounts}}{{.Source}}{{"\t"}}{{.Destination}}{{"\n"}}{{end}}' 2>/dev/null )
    if [ "$worked" -eq 0 ]; then
        report unknown WARN "no worked-on external project found under $CC_PROJECTS_DIR — per-project roster coverage not assessed" \
                      "run a Claude Code session in a project, or check $CC_PROJECTS_DIR"
    elif [ -z "$no_roster" ]; then
        report pass WARN "every worked-on project ($worked) has a COSA_VOICE_MANAGERS__ line in $FLEET_ROSTER"
    else
        report fail WARN "worked-on project(s) with no roster line:$no_roster" \
                      "echo '<KEY>=\"<Persona>\"' >> $FLEET_ROSTER   # one per key listed"
    fi
fi
else note_skip C; fi

# ══════════════════════════════════════════════════════════════════════════
# LAYER D — application / auth  (only ACCEPTANCE can answer these)
# ══════════════════════════════════════════════════════════════════════════
if layer_runs D; then
say_head "D. Application / auth"

http_code() { curl -s -o /dev/null -w '%{http_code}' --max-time "${2:-20}" "$1" 2>/dev/null; }

c="$( http_code "$APP_URL/health" 30 )"
[ "$c" = "200" ] && report pass BLOCK "app /health 200" \
                 || report fail BLOCK "app /health returned '$c'" "docker logs --tail 60 $CONTAINER"

c="$( http_code "$ARBITER_URL/health" 10 )"
[ "$c" = "200" ] && report pass WARN "arbiter /health 200" \
                 || report fail WARN "arbiter /health returned '$c'" "systemctl --user restart lupin-arbiter-app.service"

# D3b — A 200 FROM /health DOES NOT MEAN THE WATCHER IS WATCHING (2026-08-10).
#       The fleet-arbiter THREAD died on its first tick (missing sqlalchemy) and stayed
#       dead for two days while this exact check returned a clean 200 every run — the
#       process was healthy, only its worker was gone. /health now reports per-thread
#       liveness, so assert on THAT, and name which loop is down.
#       Record: src/rnd/v0.2.0/2026.08.10-arbiter-fleet-loop-silent-death.md — REMOVED by 8420e8b0a (2026-09-30); recover: git show 8420e8b0a^:src/rnd/v0.2.0/2026.08.10-arbiter-fleet-loop-silent-death.md
if [ "$c" = "200" ]; then
    dead="$( curl -s --max-time 10 "$ARBITER_URL/health" 2>/dev/null \
             | python3 -c "
import json,sys
try: b = json.load( sys.stdin )
except Exception: print( 'UNPARSEABLE' ); raise SystemExit
loops = b.get( 'loops' )
if loops is None:
    print( 'NO_LOOPS_FIELD' )                      # arbiter predates the liveness field
else:
    print( ','.join( sorted( n for n, v in loops.items() if v == 'DEAD' ) ) )
" 2>/dev/null )"
    case "$dead" in
        "")                report pass WARN "arbiter loops all alive" ;;
        NO_LOOPS_FIELD)    report fail WARN "arbiter /health has no 'loops' field — running code older than 2026-08-10; a dead worker thread would be invisible" \
                                       "redeploy the arbiter checkout, then: systemctl --user restart lupin-arbiter-app.service" ;;
        UNPARSEABLE)       report fail WARN "arbiter /health body did not parse as JSON" \
                                       "curl -s $ARBITER_URL/health" ;;
        *)                 report fail BLOCK "arbiter loop(s) DEAD: $dead — the service is up but not watching" \
                                       "journalctl --user -u lupin-arbiter-app.service | grep -A20 'Exception in thread'; then fix the cause and restart" ;;
    esac
fi

# D4 — ASSERT ACCEPTANCE, NOT PRESENCE, and prove the check can fail.
#      os.path.exists() passes on the exact shape that broke (a mode-600 key), and a
#      readable key from ANOTHER deployment sails through a readability check too —
#      it was the dev box's key, unregistered in this server's DB. So: probe the
#      endpoint the caller depends on, WITH a wrong-key control. A 200 alone does not
#      prove the key was checked; only a 401 on a bad key proves that.
KEYFILE="$REPO_ROOT/src/conf/keys/notification-api-claude-code-dev"
if [ -r "$KEYFILE" ]; then
    K="$( cat "$KEYFILE" 2>/dev/null )"
    good="$( curl -s -o /dev/null -w '%{http_code}' --max-time 20 -H "X-API-Key: $K" "$APP_URL/api/dm/list" 2>/dev/null )"
    bad="$(  curl -s -o /dev/null -w '%{http_code}' --max-time 20 -H "X-API-Key: pfv-deliberately-invalid" "$APP_URL/api/dm/list" 2>/dev/null )"
    if [ "$good" = "200" ] && [ "$bad" = "401" ]; then
        report pass BLOCK "outbound API key ACCEPTED (200) and the wrong-key control was REJECTED (401)"
    elif [ "$good" = "200" ] && [ "$bad" = "200" ]; then
        report fail BLOCK "key probe is VACUOUS — a deliberately-invalid key also returned 200, so this endpoint is not checking the key" \
                      "the probe proves nothing here; pick an endpoint that enforces X-API-Key"
    elif [ "$good" = "401" ]; then
        report fail BLOCK "outbound API key REJECTED (401) — readable, but not registered in THIS server's database" \
                      "mint one against this deployment: docker exec -w /var/lupin $CONTAINER python src/scripts/create_service_account_postgres.py --email=claude.code@lupin.deepily.ai"
    else
        report unknown BLOCK "key probe inconclusive (good=$good bad=$bad)" "curl -v -H 'X-API-Key: ...' $APP_URL/api/dm/list"
    fi
else
    report fail BLOCK "outbound key file unreadable: $KEYFILE" \
                  "ls -l $KEYFILE ; sudo chmod 644 $KEYFILE   # mode 600 + uid 1001 was the 07-25 defect"
fi

# D8 — the installer once COUNTED the hooks and never wrote them (0/8 installed).
# Event types alone are not enough (row 264a6318): the VM held all 8 types and still lacked the
# template's SessionStart entry for install_context_pressure_tick.py, so the context tick never got its
# crontab line and no session over its budget was ever reported. Every template hook command must be
# present under its event, compared through merge_cc_hooks' own command normaliser (interpreter dropped).
SETTINGS="$HOME/.claude/settings.json"
HOOKS_TEMPLATE="$REPO_ROOT/src/conf/claude-code-hooks.json"
if [ -r "$SETTINGS" ] && command -v python3 >/dev/null 2>&1; then
    # The check lives in the lib, shared with install-voice's post-install readback (pfv_cc_hooks_status).
    got="$( pfv_cc_hooks_status "$SETTINGS" "$HOOKS_TEMPLATE" "$REPO_ROOT/src/scripts/lib" 2>/dev/null )" || true
    case "$got" in
        OK)  report pass BLOCK "all 8 CC hook event-types present in settings.json, and every template hook command" ;;
        ERR) report unknown BLOCK "settings.json unparseable" "python3 -m json.tool $SETTINGS" ;;
        NOTEMPLATE) report unknown BLOCK "cannot compare settings.json with the hooks template $HOOKS_TEMPLATE" \
                       "git -C $REPO_ROOT status -- src/conf/claude-code-hooks.json src/scripts/lib/merge_cc_hooks.py" ;;
        # A plain install refuses exactly here when a live entry groups template hooks differently, so the
        # remedy names the force. The force replaces the whole hooks key (a .bak copy is kept), so it also
        # drops any live hook the template lacks; the remedy says to check for one first.
        ABSENT:*) report fail BLOCK "CC hooks STALE: settings.json lacks template hooks: ${got#ABSENT:}" \
                       "from the dev box: LUPIN_INSTALL_FORCE_HOOKS=1 src/scripts/lupin-vm.sh install-voice (a plain install refuses when a live entry groups the hooks differently; the force keeps a .bak copy and drops any live hook the template lacks, so check for one first)" ;;
        *)   report fail BLOCK "CC hooks MISSING: $got" \
                       "$VOICE_INSTALL (it writes the hooks from src/conf/claude-code-hooks.json)" ;;
    esac
else
    report unknown BLOCK "cannot read $SETTINGS" "$VOICE_INSTALL"
fi
else note_skip D; fi

# ══════════════════════════════════════════════════════════════════════════
# LAYER E — cloud / IAM (read-only)
# ══════════════════════════════════════════════════════════════════════════
if layer_runs E; then
say_head "E. Cloud / IAM"

# Two witnesses, because Claude Code runs in two places: on this VM host (the ssh shell's own
# variables, set in ~/.bashrc) and inside the container (its /proc/1/environ). Each line says which.
if [ "${CLAUDE_CODE_USE_VERTEX:-}" = "1" ]; then
    # Opus 4.8 on Vertex is GLOBAL-only. A regional value yields model-not-found,
    # which the Claude Code wizard mis-reports as "permission denied".
    [ "${CLOUD_ML_REGION:-}" = "global" ] \
        && report pass WARN "CLOUD_ML_REGION=global in the host shell (Opus 4.8 is global-only)" \
        || report fail WARN "CLOUD_ML_REGION='${CLOUD_ML_REGION:-}' in the host shell — Opus 4.8 on Vertex is GLOBAL-only" \
                      "export CLOUD_ML_REGION=global in ~/.bashrc"
    [ -n "${ANTHROPIC_VERTEX_PROJECT_ID:-}" ] \
        && report pass WARN "ANTHROPIC_VERTEX_PROJECT_ID set in the host shell" \
        || report fail WARN "ANTHROPIC_VERTEX_PROJECT_ID unset in the host shell" "export it in ~/.bashrc"
else
    report pass WARN "Vertex not enabled in the host shell (CLAUDE_CODE_USE_VERTEX != 1) — skipping host region checks"
fi
if printenv VERTEX_REGION_CLAUDE_5_OPUS >/dev/null 2>&1; then
    report fail WARN "VERTEX_REGION_CLAUDE_5_OPUS is set in the host shell — a per-model override routes ONE model elsewhere, silently" \
                  "unset VERTEX_REGION_CLAUDE_5_OPUS   # unless this is deliberate"
else
    report pass WARN "no per-model Vertex region override set in the host shell"
fi

# The witness is the CONTAINER's own environment, read from /proc/1/environ as C6 does, because
# the container is what runs Claude Code. The ssh shell's variables describe a different process:
# on 2026-10-28 a container with all three set was reported "Vertex not enabled here".
e_environ="$( docker exec "$CONTAINER" sh -c "tr '\\0' '\\n' < /proc/1/environ" 2>/dev/null )"
if [ -z "$e_environ" ]; then
    report unknown WARN "cannot read the environment of $CONTAINER, so the Vertex region checks were not made" \
                  "check that $CONTAINER is running and that /proc/1/environ is readable inside it"
else
    e_vertex="$(  pfv_environ_lookup CLAUDE_CODE_USE_VERTEX       <<< "$e_environ" )" || e_vertex=""
    e_region="$(  pfv_environ_lookup CLOUD_ML_REGION              <<< "$e_environ" )" || e_region=""
    e_project="$( pfv_environ_lookup ANTHROPIC_VERTEX_PROJECT_ID  <<< "$e_environ" )" || e_project=""
    if [ "$e_vertex" = "1" ]; then
        # Opus 4.8 on Vertex is GLOBAL-only. A regional value yields model-not-found,
        # which the Claude Code wizard mis-reports as "permission denied".
        [ "$e_region" = "global" ] \
            && report pass WARN "CLOUD_ML_REGION=global in $CONTAINER (Opus 4.8 is global-only)" \
            || report fail WARN "CLOUD_ML_REGION='$e_region' in $CONTAINER — Opus 4.8 on Vertex is GLOBAL-only" \
                          "set LUPIN_VERTEX_REGION=global in $( basename "$ENV_FILE" ) (or leave it unset), then up -d --no-deps --force-recreate $SERVICE"
        [ -n "$e_project" ] \
            && report pass WARN "ANTHROPIC_VERTEX_PROJECT_ID set in $CONTAINER" \
            || report fail WARN "ANTHROPIC_VERTEX_PROJECT_ID unset in $CONTAINER" \
                          "src/scripts/lupin-vm.sh push-project-id, then up -d --no-deps --force-recreate $SERVICE"
    else
        report pass WARN "Vertex not enabled in $CONTAINER (CLAUDE_CODE_USE_VERTEX != 1) — skipping region checks"
    fi

    # CC 2.1.220 added VERTEX_REGION_CLAUDE_5_OPUS. An unguarded per-model override
    # silently routes a SINGLE model to another region, where it runs, bills, and logs
    # nothing. Opus is the expensive one.
    if pfv_environ_lookup VERTEX_REGION_CLAUDE_5_OPUS <<< "$e_environ" >/dev/null; then
        report fail WARN "VERTEX_REGION_CLAUDE_5_OPUS is set in $CONTAINER — a per-model override routes ONE model elsewhere, silently" \
                      "remove VERTEX_REGION_CLAUDE_5_OPUS from the environment of $CONTAINER   # unless this is deliberate"
    else
        report pass WARN "no per-model Vertex region override set in $CONTAINER"
    fi
fi
else note_skip E; fi

# ══════════════════════════════════════════════════════════════════════════
say_head "Summary"
printf "phase=%s   passed=%d   warnings=%d   blocking=%d   layers-skipped=%d\n" \
       "$PHASE" "$passed" "$warned" "$blocking" "$skipped"
printf "\n%s\n" "A green preflight means THESE assertions hold — never that the VM is fine."
if [ "$blocking" -eq 0 ]; then
    printf "${GREEN}${BOLD}PREFLIGHT PASSED${NC} (%d warning(s), non-blocking)\n" "$warned"
    exit 0
fi
printf "${RED}${BOLD}PREFLIGHT FAILED${NC} — %d blocking\n" "$blocking"
exit 1
