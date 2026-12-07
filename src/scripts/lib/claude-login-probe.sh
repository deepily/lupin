#!/usr/bin/env bash
#
# claude-login-probe.sh — the Claude Code login expiry probe, as a function shared by three doors.
#
# Source it, then call probe_claude_login <container>. The caller supplies run_cmd, say_ok, say_fail and
# remedy, as preflight-test-secret-probe.sh asks of its caller. The three doors are the test preflight, the
# standalone check-claude-login.sh and the dev bounce.
#
# A container keeps its own Claude Code login in its own volume. Once it expires every Claude Code job in
# that container fails, and the SDK's own text for it is the word "success". The one-line python in the container
# prints two numbers, the length of the refresh token and the expiry, never a token.
#
# An expiry of 0 with a blank refresh token is what the CLI writes after the server rejects that token (measured
# 7 Dec 2026, CLI 2.1.317). It makes no network call in that state, so only a browser login helps. An expiry of 0
# with a refresh token it treats as lapsed.
#
# That field is the short-lived access token, about 8 hours. A lapsed one is not a lost login: the CLI renews it
# from the refresh token on its next call. So a lapsed expiry gets one cheap `claude -p` call and a second read,
# and the verdict is "expired" only when that renewal did not move the expiry. Measured 9 Nov 2026 in
# lupin-rest-test with no browser login: expiry 8 Nov 08:02Z, one call, expiry 9 Nov 23:53Z, refresh token kept.
#
# The helper is found by this file's own directory, so it resolves from any working directory and from a
# caller that sets -e: every command whose failure is a verdict is guarded with || here.

CLAUDE_LOGIN_PROBE_DIR="$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" && pwd )"

# _claude_login_verdict
#
# Requires:  $1 = container name; run_cmd defined by the caller
# Ensures:   prints the helper's one-line verdict ( valid | expired | signed-out | unreadable, then a detail ) for the login now on disk
_claude_login_verdict() {
    local fields refresh_len="" expires_ms=""
    fields="$( run_cmd docker exec "$1" python3 -c "import json; v = json.load( open( '/home/rruiz/.claude/.credentials.json' ) )[ 'claudeAiOauth' ]; print( len( v.get( 'refreshToken' ) or '' ), v[ 'expiresAt' ] )" 2>/dev/null )" || fields=""
    read -r refresh_len expires_ms <<< "${fields}" || true
    python3 "${CLAUDE_LOGIN_PROBE_DIR}/claude_login_expiry.py" "${expires_ms}" "${refresh_len}" || true
}

# probe_claude_login
#
# Requires:  $1 = container name; run_cmd, say_ok, say_fail and remedy defined by the caller
# Ensures:   calls say_ok for a valid login, or for one that a single renewing call made valid; say_fail plus
#            remedy for an expired one that stays expired (including a renewing call that hangs past
#            CLAUDE_LOGIN_RENEW_TIMEOUT seconds, default 60), for a signed-out one and for an unreadable one; returns 0
#            always, so a caller that exits on error is never ended by an expired login
#            only a lapsed login is renewed: never an unreadable or a signed-out one
probe_claude_login() {
    local container="$1" verdict status detail renewed=""
    verdict="$( _claude_login_verdict "${container}" )"
    status="${verdict%% *}"
    detail="${verdict#* }"
    if [ "$status" = "expired" ]; then
        run_cmd timeout "${CLAUDE_LOGIN_RENEW_TIMEOUT:-60}" docker exec "${container}" claude -p "Reply with the single word ok" --max-turns 1 >/dev/null 2>&1 || true
        verdict="$( _claude_login_verdict "${container}" )"
        status="${verdict%% *}"
        detail="${verdict#* }"
        [ "$status" = "valid" ] && renewed=" (renewed from the refresh token)"
    fi
    case "$status" in
        valid)
            say_ok "claude login in ${container} expires ${detail}${renewed}"
            ;;
        expired)
            say_fail "claude login in ${container} expired ${detail}; every Claude Code job there fails until it is renewed"
            remedy "docker exec -it ${container} claude /login   (needs a browser login by the account owner)"
            ;;
        signed-out)
            say_fail "claude login in ${container} is signed out (${detail}); every Claude Code job there fails until someone logs in"
            remedy "docker exec -it ${container} claude /login   (needs a browser login by the account owner)"
            ;;
        *)
            say_fail "claude login expiry in ${container} could not be read (${detail})"
            remedy "docker exec -it ${container} claude /login   (needs a browser login by the account owner), then run this again"
            ;;
    esac
    return 0
}
