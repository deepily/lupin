#!/bin/bash
#
# install-cosa-voice.sh — Idempotent cosa-voice MCP onboarding bootstrapper
#
# Registers the cosa-voice MCP server at user scope (global) so it's
# available in every Claude Code session regardless of project directory.
# Auto-detection handles project identification — no MCP_PROJECT needed.
#
# Usage:
#   install-cosa-voice.sh               # Validate + install/update + verify
#   install-cosa-voice.sh --check-only  # Validate and report (no writes)
#   install-cosa-voice.sh --uninstall   # Remove cosa-voice from global config
#   install-cosa-voice.sh --verbose     # Extra diagnostic output
#   install-cosa-voice.sh --config-block=Lupin:+Testing-GCS   # Register another INI block
#

set -e

# ── Colors ───────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

# ── Parse arguments ──────────────────────────────────────────────────────
MODE="install"
VERBOSE=false
CONFIG_BLOCK_ARG=""

for arg in "$@"; do
    case "$arg" in
        --check-only) MODE="check" ;;
        --uninstall)  MODE="uninstall" ;;
        --verbose)    VERBOSE=true ;;
        --config-block=*)
            CONFIG_BLOCK_ARG="${arg#--config-block=}"
            case "$CONFIG_BLOCK_ARG" in
                ""|*[!A-Za-z0-9:+_-]*)
                    echo -e "${RED}--config-block needs a block id of letters, digits and : + _ - (got '$CONFIG_BLOCK_ARG')${NC}"
                    exit 1
                    ;;
            esac
            ;;
        --help|-h)
            echo "Usage: install-cosa-voice.sh [--check-only] [--uninstall] [--verbose] [--config-block=<id>]"
            echo ""
            echo "Modes:"
            echo "  (default)     Validate + install/update global MCP registration + verify"
            echo "  --check-only  Validate prerequisites and report without writing"
            echo "  --uninstall   Remove cosa-voice from global MCP config"
            echo ""
            echo "Options:"
            echo "  --verbose     Extra diagnostic output"
            echo "  --config-block=<id>  INI block the MCP server reads, e.g. Lupin:+Testing-GCS"
            echo "                       (beats LUPIN_MCP_CONFIG_BLOCK; default Lupin:+Development)"
            exit 0
            ;;
        *)
            echo -e "${RED}Unknown argument: $arg${NC}"
            echo "Run with --help for usage"
            exit 1
            ;;
    esac
done

# ── Header ───────────────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}=========================================="
echo "  cosa-voice MCP Onboarding Bootstrapper"
echo -e "==========================================${NC}"
echo ""

# ── Track results for summary ────────────────────────────────────────────
PASS_COUNT=0
FAIL_COUNT=0
WARN_COUNT=0

pass_check() {
    echo -e "  ${GREEN}✓${NC} $1"
    PASS_COUNT=$((PASS_COUNT + 1))
}

fail_check() {
    echo -e "  ${RED}✗${NC} $1"
    FAIL_COUNT=$((FAIL_COUNT + 1))
}

warn_check() {
    echo -e "  ${YELLOW}⚠${NC} $1"
    WARN_COUNT=$((WARN_COUNT + 1))
}

# ══════════════════════════════════════════════════════════════════════════
# PREREQUISITE CHECKS (all modes)
# ══════════════════════════════════════════════════════════════════════════

echo -e "${CYAN}Prerequisite Checks${NC}"
echo ""

# 1. LUPIN_ROOT
if [ -z "$LUPIN_ROOT" ]; then
    fail_check "LUPIN_ROOT not set"
    echo ""
    echo "    Add to ~/.bashrc or ~/.zshrc:"
    echo "      export LUPIN_ROOT=\"/path/to/lupin\""
    echo ""
    exit 1
elif [ ! -d "$LUPIN_ROOT" ]; then
    fail_check "LUPIN_ROOT directory does not exist: $LUPIN_ROOT"
    exit 1
else
    pass_check "LUPIN_ROOT = $LUPIN_ROOT"
fi

# 2. CC-integration venv (LUPIN_CC_VENV)
# The MCP server + the 7 python hooks run as the OPERATOR in their Claude Code
# session — NOT as the app or the arbiter. They need a venv the operator OWNS,
# holding just the host closure (fastmcp/requests/pydantic). On the dev box that
# is $LUPIN_ROOT/.venv (operator-owned). On the GCP test VM, $LUPIN_ROOT/.venv is
# a symlink -> .venv-arbiter (uid-1001, the arbiter's venv) — registering against
# it mis-points the whole CC integration (missing deps + unwritable). So the venv
# is resolved from LUPIN_CC_VENV (default $LUPIN_ROOT/.venv, per-machine override),
# PROVISIONED here (create + install the closure), and guarded against a foreign
# service venv. See task 81a24c93.
CC_VENV_REQS="fastmcp==2.14.2 requests pydantic regex pytz"   # host closure — cosa_voice_mcp.py + the 8 hooks + their TRANSITIVE in-repo chain (cosa.utils.util pulls regex; config/tz pulls pytz). Confirmed complete 2026-07-24 by MCP connecting (30 tools) on the VM. Everything else is stdlib or in-repo via PYTHONPATH.
LUPIN_CC_VENV="${LUPIN_CC_VENV:-$LUPIN_ROOT/.venv}"

# The reuse lookups run in the voice server and import claude-agent-sdk, at the version pyproject.toml pins.
if [ "$MODE" = "install" ]; then
    # shellcheck source=lib/preflight-vm-lib.sh
    . "$LUPIN_ROOT/src/scripts/lib/preflight-vm-lib.sh"
    SDK_PIN="$( pfv_pinned_version "$LUPIN_ROOT/pyproject.toml" claude-agent-sdk )" \
        || { fail_check "no single claude-agent-sdk==<version> line in $LUPIN_ROOT/pyproject.toml (nothing was changed)"; exit 1; }
    CC_VENV_REQS="$CC_VENV_REQS claude-agent-sdk==$SDK_PIN"
fi

# Preflight: refuse a CC venv that is a symlink into a foreign-uid service venv
# (catches the arbiter-symlink collision loudly instead of a cryptic permission /
# ModuleNotFound failure at first hook fire).
if [ -L "$LUPIN_CC_VENV" ]; then
    link_target="$( readlink -f "$LUPIN_CC_VENV" )"
    venv_uid="$( stat -c '%u' "$link_target" 2>/dev/null )"
    if [ -n "$venv_uid" ] && [ "$venv_uid" != "$( id -u )" ]; then
        fail_check "LUPIN_CC_VENV ($LUPIN_CC_VENV) is a symlink -> $link_target owned by uid $venv_uid (you are uid $( id -u ))"
        echo ""
        echo "    That is another service's venv (e.g. the arbiter's .venv-arbiter) — do NOT register against it."
        echo "    Point LUPIN_CC_VENV at a venv you own and re-run:"
        echo "      LUPIN_CC_VENV=\$HOME/.venv-lupin-mcp bash $0"
        echo ""
        exit 1
    fi
fi

VENV_PYTHON="$LUPIN_CC_VENV/bin/python"
if [ ! -f "$VENV_PYTHON" ]; then
    echo "  Provisioning CC venv at $LUPIN_CC_VENV (Python 3.13)..."
    if command -v uv &> /dev/null; then
        uv venv "$LUPIN_CC_VENV" --python 3.13          || { fail_check "uv venv failed for $LUPIN_CC_VENV"; exit 1; }
        uv pip install --python "$VENV_PYTHON" $CC_VENV_REQS || { fail_check "CC venv dependency install failed"; exit 1; }
    else
        python3 -m venv "$LUPIN_CC_VENV"                 || { fail_check "python3 -m venv failed for $LUPIN_CC_VENV"; exit 1; }
        "$VENV_PYTHON" -m pip install --quiet --upgrade pip
        "$VENV_PYTHON" -m pip install $CC_VENV_REQS      || { fail_check "CC venv dependency install failed"; exit 1; }
    fi
    pass_check "CC venv provisioned: $LUPIN_CC_VENV"
else
    # Pre-existing venv — ensure the closure is present (idempotent, cheap no-op if satisfied).
    # An install stops when this fails; the other two modes only report, so they stay usable offline.
    if [ "$MODE" = "install" ]; then
        if command -v uv &> /dev/null; then
            uv pip install --python "$VENV_PYTHON" $CC_VENV_REQS || { fail_check "CC venv dependency install failed"; exit 1; }
        else
            "$VENV_PYTHON" -m pip install --quiet $CC_VENV_REQS  || { fail_check "CC venv dependency install failed"; exit 1; }
        fi
    elif command -v uv &> /dev/null; then
        uv pip install --python "$VENV_PYTHON" $CC_VENV_REQS > /dev/null 2>&1 || true
    fi
    pass_check "CC venv found: $LUPIN_CC_VENV"
fi

# Persist LUPIN_CC_VENV so hook subprocesses + fresh shells resolve the SAME
# interpreter (the hooks fall back to $LUPIN_ROOT/.venv when it is unset). Only
# when non-default, to keep the dev-box ~/.bashrc clean.
if [ "$LUPIN_CC_VENV" != "$LUPIN_ROOT/.venv" ]; then
    CC_VENV_EXPORT="export LUPIN_CC_VENV=$LUPIN_CC_VENV"
    grep -qxF "$CC_VENV_EXPORT" "$HOME/.bashrc" 2>/dev/null || echo "$CC_VENV_EXPORT" >> "$HOME/.bashrc"
fi

# 3. MCP server file
MCP_SERVER="$LUPIN_ROOT/src/lupin_mcp/cosa_voice_mcp.py"
if [ ! -f "$MCP_SERVER" ]; then
    fail_check "MCP server not found: $MCP_SERVER"
    exit 1
else
    pass_check "MCP server file found"
fi

# 3a. INI config-manager args for the MCP server's spawn path.
# spawn_sessions reads the per-role worker model (`cc session spawn model *`) through a
# ConfigurationManager built from LUPIN_CONFIG_MGR_CLI_ARGS. The registration used to omit it,
# so the build failed, every role resolved to no model, and workers inherited the user default
# (row c9252819). Paths are relative to the project root, so the value is host-independent;
# only the block is overridable. --config-block beats the environment variable, so a caller
# such as `lupin-vm.sh install-voice` can name the block its host's :7999 container reads (row 0b043102).
LUPIN_MCP_CONFIG_BLOCK="${LUPIN_MCP_CONFIG_BLOCK:-Lupin:+Development}"
if [ -n "$CONFIG_BLOCK_ARG" ]; then LUPIN_MCP_CONFIG_BLOCK="$CONFIG_BLOCK_ARG"; fi
CONFIG_MGR_CLI_ARGS="config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini config_block_id=$LUPIN_MCP_CONFIG_BLOCK"
pass_check "LUPIN_CONFIG_MGR_CLI_ARGS = $CONFIG_MGR_CLI_ARGS"

# 4. Claude CLI
if ! command -v claude &> /dev/null; then
    fail_check "claude CLI not found on PATH"
    echo ""
    echo "    Install Claude Code: https://docs.anthropic.com/en/docs/claude-code"
    echo ""
    exit 1
else
    pass_check "claude CLI available"
fi

# 5. ~/.lupin/config
LUPIN_CONFIG="$HOME/.lupin/config"
if [ ! -f "$LUPIN_CONFIG" ]; then
    fail_check "~/.lupin/config not found"
    echo ""
    echo "    Create it with at minimum:"
    echo "      [environments]"
    echo "      default = local"
    echo ""
    echo "      [local]"
    echo "      api_url = http://localhost:7999"
    echo "      global_notification_recipient = your@email.com"
    echo ""
    exit 1
else
    # Check for [local] section
    if grep -q "^\[local\]" "$LUPIN_CONFIG" 2>/dev/null; then
        pass_check "~/.lupin/config found with [local] section"
    else
        fail_check "~/.lupin/config exists but missing [local] section"
        exit 1
    fi
fi

# 5a. Outbound X-API-Key readable BY THIS USER
#
# The MCP server reads this key to authenticate its outbound calls to
# /api/dm/* and /api/tasks/*. It is gitignored (src/conf/keys/**), so on a
# freshly provisioned host it is copied in out-of-band — and can land owned by
# a different uid. On lupin-host-test (2026-07-25) it arrived mode 600 owned by
# uid 1001 while the MCP server ran as the login user: the file EXISTED, so an
# existence check would have passed, and every DM verb failed with
# missing_auth_header. Test readability, not presence.
API_KEY_FILE="$LUPIN_ROOT/src/conf/keys/notification-api-claude-code-dev"
if [ ! -f "$API_KEY_FILE" ]; then
    fail_check "outbound API key not found: $API_KEY_FILE"
    echo ""
    echo "    Without it the MCP server's DM and task-store verbs fail with"
    echo "    missing_auth_header. Copy the key from a provisioned host:"
    echo "      scp <host>:$API_KEY_FILE $API_KEY_FILE"
    echo ""
    exit 1
elif [ ! -r "$API_KEY_FILE" ]; then
    fail_check "outbound API key present but NOT READABLE by $(whoami) (uid $(id -u))"
    echo ""
    echo "    $( stat -c 'mode %a, owner uid %u' "$API_KEY_FILE" 2>/dev/null )"
    echo ""
    echo "    The MCP server runs as you — it cannot read this file, so DM and"
    echo "    task-store verbs will fail with missing_auth_header. Remedy:"
    echo "      sudo chmod 644 $API_KEY_FILE"
    echo ""
    exit 1
else
    pass_check "outbound API key readable"
fi

# 6. Server reachable (soft check)
SERVER_URL="${LUPIN_APP_SERVER_URL:-http://localhost:7999}"
SERVER_URL_EXPLICIT=0; [ -n "${LUPIN_APP_SERVER_URL:-}" ] && SERVER_URL_EXPLICIT=1
if curl -s --head --max-time 2 "$SERVER_URL/docs" > /dev/null 2>&1; then
    pass_check "Lupin server reachable at $SERVER_URL"
    SERVER_REACHABLE=1
else
    warn_check "Lupin server not reachable at $SERVER_URL (start with run-fastapi-lupin.sh)"
    SERVER_REACHABLE=0
fi

# 6a. Outbound X-API-Key ACCEPTED by that server
#
# Readability (5a) is necessary but not sufficient. API keys are registered
# per-host in the server's own database, while `src/conf/keys/**` is gitignored
# and therefore copied in by hand — so a host can end up holding a perfectly
# readable key that belongs to a DIFFERENT deployment.
#
# That is precisely what lupin-host-test held on 2026-07-25: the dev box's key,
# rsync'd in during provisioning, readable, correct in shape, and answered 401
# "Invalid or inactive API key" by the test server. Two failures stacked — a
# permission one hiding a wrong-value one — and fixing only the first moved the
# error from missing_auth_header to 401 without restoring service.
#
# A deployment health check, which is the one sanctioned use of curl here.
if [ "$SERVER_REACHABLE" = "1" ]; then
    KEY_VALUE="$( tr -d '[:space:]' < "$API_KEY_FILE" )"
    AUTH_CODE="$( curl -s -o /dev/null -w '%{http_code}' --max-time 5 \
                  -H "X-API-Key: $KEY_VALUE" "$SERVER_URL/api/dm/list?limit=1" 2>/dev/null )"
    case "$AUTH_CODE" in
        200)
            pass_check "outbound API key accepted by $SERVER_URL"
            ;;
        401|403)
            fail_check "outbound API key REJECTED by $SERVER_URL (HTTP $AUTH_CODE)"
            echo ""
            echo "    The key is readable but not registered/active on THIS server."
            echo "    A key copied from another deployment reads fine and authenticates"
            echo "    nowhere. Install this host's own key:"
            echo "      sudo cp ~/.lupin/notification-api.key $API_KEY_FILE"
            echo "      sudo chmod 644 $API_KEY_FILE"
            echo ""
            exit 1
            ;;
        *)
            warn_check "outbound API key check inconclusive (HTTP ${AUTH_CODE:-none} from $SERVER_URL/api/dm/list)"
            ;;
    esac
fi

echo ""

# ══════════════════════════════════════════════════════════════════════════
# CHECK EXISTING REGISTRATION
# ══════════════════════════════════════════════════════════════════════════

echo -e "${CYAN}MCP Registration Status${NC}"
echo ""

# Check registration by inspecting config files directly
# NOTE: user-scope MCP servers live in ~/.claude.json top-level "mcpServers",
# NOT in ~/.claude/settings.json. The settings.json file holds hooks/permissions only.
SETTINGS_FILE="$HOME/.claude/settings.json"
USER_CONFIG_FILE="$HOME/.claude.json"
HAS_LOCAL=false
HAS_USER=false

# Check local scope (.mcp.json in cwd)
if [ -f ".mcp.json" ]; then
    if python3 -c "
import json
with open( '.mcp.json' ) as f:
    cfg = json.load( f )
exit( 0 if 'cosa-voice' in cfg.get( 'mcpServers', {} ) else 1 )
" 2>/dev/null; then
        HAS_LOCAL=true
        warn_check "cosa-voice registered at local scope (.mcp.json — will migrate to global)"
    fi
fi

# Check user scope (~/.claude.json top-level mcpServers)
if [ -f "$USER_CONFIG_FILE" ]; then
    if python3 -c "
import json
with open( '$USER_CONFIG_FILE' ) as f:
    cfg = json.load( f )
exit( 0 if 'cosa-voice' in cfg.get( 'mcpServers', {} ) else 1 )
" 2>/dev/null; then
        HAS_USER=true
        pass_check "cosa-voice registered at user scope (global)"
    fi
fi

if [ "$HAS_LOCAL" = false ] && [ "$HAS_USER" = false ]; then
    warn_check "cosa-voice not registered"
fi

# Hook count
HOOK_COUNT=0
if [ -f "$SETTINGS_FILE" ]; then
    # Count hook types that have entries
    HOOK_COUNT=$(python3 -c "
import json
with open( '$SETTINGS_FILE' ) as f:
    s = json.load( f )
hooks = s.get( 'hooks', {} )
count = sum( 1 for v in hooks.values() if isinstance( v, list ) and len( v ) > 0 )
print( count )
" 2>/dev/null || echo "0")
fi

if [ "$HOOK_COUNT" -ge 8 ]; then
    pass_check "Hooks: $HOOK_COUNT/8 registered"
elif [ "$HOOK_COUNT" -gt 0 ]; then
    warn_check "Hooks: $HOOK_COUNT/8 registered (some missing)"
else
    warn_check "Hooks: 0/8 registered"
fi

echo ""

# ══════════════════════════════════════════════════════════════════════════
# MODE-SPECIFIC ACTIONS
# ══════════════════════════════════════════════════════════════════════════

if [ "$MODE" = "check" ]; then
    # ── Check-only mode ──────────────────────────────────────────────
    echo -e "${CYAN}Summary (check-only mode — no changes made)${NC}"
    echo ""
    echo -e "  ${GREEN}✓ Passed${NC}: $PASS_COUNT"
    [ "$WARN_COUNT" -gt 0 ] && echo -e "  ${YELLOW}⚠ Warnings${NC}: $WARN_COUNT"
    [ "$FAIL_COUNT" -gt 0 ] && echo -e "  ${RED}✗ Failed${NC}: $FAIL_COUNT"
    echo ""
    exit 0

elif [ "$MODE" = "uninstall" ]; then
    # ── Uninstall mode ───────────────────────────────────────────────
    echo -e "${CYAN}Uninstalling cosa-voice MCP...${NC}"
    echo ""

    if claude mcp remove cosa-voice 2>/dev/null; then
        pass_check "cosa-voice removed from MCP config"
    else
        warn_check "cosa-voice was not registered (nothing to remove)"
    fi
    echo ""
    echo -e "${GREEN}Done.${NC} Hooks are NOT removed (manage separately in ~/.claude/settings.json)"
    echo ""
    exit 0

else
    # ── Install mode (default) ───────────────────────────────────────
    echo -e "${CYAN}Installing cosa-voice MCP (user scope)...${NC}"
    echo ""

    # ── Carry the reuse-check settings across the re-add ─────────────
    # The remove-then-add below rebuilds the entry from scratch, so a value that was only in the old entry
    # would be dropped (plan 3 section 12.3 D3, first caution). Each setting is taken from this shell if set.
    # The pack size is otherwise kept from the registration about to be removed, and failing that is
    # reuse_ledger.LOOKUP_PACK_SIZE. The token ceiling is otherwise reuse_ledger.LOOKUP_CEILING_TOKENS, the one
    # constant the capacity check reads, so the live ceiling and the checked one cannot drift apart; an older
    # ceiling in the old entry is not carried over. Each is checked
    # here, before anything is removed: a wrong value makes every reuse lookup fail with BAD_SPEND_LIMIT, and
    # an install that stops leaves the old entry whole.
    REUSE_PASSTHROUGH_VARS="LUPIN_REUSE_JEV_PACK_SIZE LUPIN_REUSE_JEV_TOKEN_CEILING"
    REUSE_ENV_ARGS=()
    for var in $REUSE_PASSTHROUGH_VARS; do
        value="${!var:-}"
        if [ -z "$value" ] && [ "$var" = "LUPIN_REUSE_JEV_TOKEN_CEILING" ]; then
            value="$( PYTHONPATH="$LUPIN_ROOT/src" python3 -c "from lupin_mcp import reuse_ledger as rl; print( rl.LOOKUP_CEILING_TOKENS )" 2>/dev/null || true )"
            [ -z "$value" ] && warn_check "could not read reuse_ledger.LOOKUP_CEILING_TOKENS, so no token ceiling is written"
        elif [ -z "$value" ] && [ "$HAS_USER" = true ]; then
            value="$( python3 -c "
import json, sys
with open( sys.argv[1] ) as f:
    env = json.load( f ).get( 'mcpServers', {} ).get( 'cosa-voice', {} ).get( 'env', {} )
print( env.get( sys.argv[2], '' ) )
" "$USER_CONFIG_FILE" "$var" 2>/dev/null || true )"
        fi
        if [ -z "$value" ] && [ "$var" = "LUPIN_REUSE_JEV_PACK_SIZE" ]; then
            value="$( PYTHONPATH="$LUPIN_ROOT/src" python3 -c "from lupin_mcp import reuse_ledger as rl; print( rl.LOOKUP_PACK_SIZE )" 2>/dev/null || true )"
            [ -z "$value" ] && warn_check "could not read reuse_ledger.LOOKUP_PACK_SIZE, so no pack size is written"
        fi
        [ -z "$value" ] && continue
        if ! [[ "$value" =~ ^[1-9][0-9]*$ ]]; then
            fail_check "$var must be a positive whole number, got '$value' (nothing was changed)"
            exit 1
        fi
        REUSE_ENV_ARGS+=( -e "$var=$value" )
        pass_check "$var = $value (kept in the registration)"
    done

    # Remove stale local-scope registration if present
    if [ "$HAS_LOCAL" = true ]; then
        echo "  Removing local-scope registration..."
        claude mcp remove cosa-voice -s local 2>/dev/null || true
        pass_check "Removed local-scope registration"
    fi

    # Remove existing user-scope registration for idempotent re-add
    if [ "$HAS_USER" = true ]; then
        echo "  Removing existing user-scope registration (will re-add)..."
        claude mcp remove cosa-voice -s user 2>/dev/null || true
    fi

    # Register at user scope (global)
    echo "  Registering at user scope..."
    # NOTE: server name MUST come before -e flags. The claude CLI's -e is variadic
    # and will greedily consume the server name as another env var value otherwise.
    if claude mcp add \
        --scope user \
        --transport stdio \
        cosa-voice \
        -e "PYTHONPATH=$LUPIN_ROOT/src" \
        -e "LUPIN_ROOT=$LUPIN_ROOT" \
        -e "LUPIN_CONFIG_MGR_CLI_ARGS=$CONFIG_MGR_CLI_ARGS" \
        "${REUSE_ENV_ARGS[@]}" \
        -- "$VENV_PYTHON" "$MCP_SERVER" 2>/dev/null; then
        pass_check "cosa-voice registered at user scope (global)"
    else
        fail_check "Failed to register cosa-voice"
        echo ""
        echo "    Try manually:"
        echo "      claude mcp add --scope user --transport stdio cosa-voice \\"
        echo "        -e \"PYTHONPATH=$LUPIN_ROOT/src\" \\"
        echo "        -e \"LUPIN_ROOT=$LUPIN_ROOT\" \\"
        echo "        -e \"LUPIN_CONFIG_MGR_CLI_ARGS=$CONFIG_MGR_CLI_ARGS\" \\"
        echo "        -- \"$VENV_PYTHON\" \"$MCP_SERVER\""
        echo ""
        exit 1
    fi

    # ── Install the CC hooks from the canonical in-repo template ──────
    # Merges src/conf/claude-code-hooks.json into ~/.claude/settings.json by way of
    # src/scripts/lib/merge_cc_hooks.py, replacing ONLY the "hooks" key and preserving
    # every other setting. The helper REFUSES, and leaves settings untouched, when the
    # settings hold a hook entry the template does not carry exactly (row ea27d263): a plain
    # replace used to delete live guard hooks and leave only a .bak copy. Opt in to the
    # overwrite with LUPIN_INSTALL_FORCE_HOOKS=1; the .bak copy is still made first.
    # Commands are $LUPIN_ROOT / $PLANNING_IS_PROMPTING_ROOT relative, so the
    # SAME template ports to any host where those env vars are exported.
    HOOKS_TEMPLATE="$LUPIN_ROOT/src/conf/claude-code-hooks.json"
    HOOKS_MERGER="$LUPIN_ROOT/src/scripts/lib/merge_cc_hooks.py"
    echo "  Installing CC hooks (SessionStart, Stop, PreToolUse, ... 8 event types)..."
    if [ ! -f "$HOOKS_TEMPLATE" ]; then
        warn_check "Hooks template missing: $HOOKS_TEMPLATE (skipping hook install)"
    else
        mkdir -p "$HOME/.claude"
        FORCE_HOOKS_ARG=""
        [ "${LUPIN_INSTALL_FORCE_HOOKS:-0}" = "1" ] && FORCE_HOOKS_ARG="--force"
        # `set -e` is on: capture the exit code with `||`, or a refusal would end the whole install.
        HOOKS_RC=0
        python3 "$HOOKS_MERGER" "$SETTINGS_FILE" "$HOOKS_TEMPLATE" $FORCE_HOOKS_ARG || HOOKS_RC=$?
        if [ "$HOOKS_RC" -eq 0 ]; then
            pass_check "CC hooks installed (8/8)"
        elif [ "$HOOKS_RC" -eq 3 ]; then
            warn_check "CC hook install REFUSED: $SETTINGS_FILE holds hook entries the template does not carry exactly (listed above). Settings left untouched. Correct the template at $HOOKS_TEMPLATE, or re-run with LUPIN_INSTALL_FORCE_HOOKS=1 (a .bak copy is kept)."
        else
            warn_check "CC hook install failed (exit $HOOKS_RC) — merge $HOOKS_TEMPLATE into $SETTINGS_FILE manually"
        fi
    fi

    # ── End-to-end test notification ─────────────────────────────────
    # Row 80535f46: a failed send used to be a warning and the installer still exited 0.
    # The helper keeps the notifier's own status and message. Exit 0 delivered, 3 skipped
    # (server reached, nobody listening), 1 failed. No server to reach is also a skip.
    INSTALL_RC=0
    # shellcheck source=lib/installer-notify-step.sh
    . "$LUPIN_ROOT/src/scripts/lib/installer-notify-step.sh"
    run_test_notification

    # ── Summary ──────────────────────────────────────────────────────
    echo ""
    echo -e "${BOLD}=========================================="
    echo "  Installation Complete"
    echo -e "==========================================${NC}"
    echo ""
    echo -e "  ${GREEN}✓ Passed${NC}: $PASS_COUNT"
    [ "$WARN_COUNT" -gt 0 ] && echo -e "  ${YELLOW}⚠ Warnings${NC}: $WARN_COUNT"
    [ "$FAIL_COUNT" -gt 0 ] && echo -e "  ${RED}✗ Failed${NC}: $FAIL_COUNT"
    echo ""
    echo "  cosa-voice is now available in ALL Claude Code sessions."
    echo "  Project auto-detection handles identification — no per-project config needed."
    echo ""
    echo "  To verify, start Claude Code and run:"
    echo "    get_session_info()"
    echo ""
    exit "$INSTALL_RC"
fi
