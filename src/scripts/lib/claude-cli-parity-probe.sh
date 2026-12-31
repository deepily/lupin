#!/usr/bin/env bash
#
# claude-cli-parity-probe.sh — warn when a container's bundled Claude Code is behind the host's.
#
# Bounded Claude Code jobs run the CLI that ships inside the claude-agent-sdk wheel, and the image
# pins that wheel, so nothing moves the container's CLI until someone bumps the pin. Measured
# 2026-11-02: host 2.1.317, image 2.1.161, a lag of 156 releases nobody had noticed.
#
# This reads two version strings and compares them. It runs no Claude Code job and reads no token.
#
# Source this file, then call:  probe_claude_cli_parity <container>
#   CLAUDE_CLI_MAX_LAG   how many releases behind is tolerated (default 10)
# It prints "[OK]" or "[WARN]" through say_ok / say_warn when the caller defines them, else with printf.
# Return: 0 within the limit, 1 too far behind, 2 a version could not be read.

CLAUDE_CLI_MAX_LAG="${CLAUDE_CLI_MAX_LAG:-10}"

# cli_version_lag <host> <image> — print how many releases the image is behind.
# Both are "X.Y.Z". A different major or minor counts as the limit plus one, since the patch
# numbers of two minors cannot be subtracted. An image ahead of the host is a lag of 0.
cli_version_lag() {
    local host="$1" image="$2"
    local h_mm="${host%.*}" i_mm="${image%.*}"
    if [[ "${h_mm}" != "${i_mm}" ]]; then
        local h_key i_key
        h_key=$(( ${h_mm%%.*} * 100000 + ${h_mm##*.} ))
        i_key=$(( ${i_mm%%.*} * 100000 + ${i_mm##*.} ))
        if (( i_key > h_key )); then printf "0\n"; else printf "%s\n" $(( CLAUDE_CLI_MAX_LAG + 1 )); fi
        return 0
    fi
    local lag=$(( ${host##*.} - ${image##*.} ))
    (( lag < 0 )) && lag=0
    printf "%s\n" "${lag}"
}

_cli_parity_say() {
    local kind="$1" text="$2"
    if declare -F "say_${kind}" >/dev/null; then "say_${kind}" "${text}"; else printf "[%s] %s\n" "${kind^^}" "${text}"; fi
}

# The two commands that put a new image under a container. The tag is a person's choice: candidates are never reused.
claude_image_rebuild_steps() {
    printf "in the main checkout: DOCKER_BUILDKIT=1 docker build -f docker/lupin/Dockerfile -t lupin:<next>-candidate . ; set that tag on %s in docker-compose.yml ; docker compose up -d --force-recreate %s" "$1" "$1"
}

# Compare the container's claude-agent-sdk with the pin (row 65cf5aec, item 3). $2 = the checkout. Always returns 0.
probe_image_sdk_pin() {
    local container="$1" root="$2" pin image
    # shellcheck source=preflight-vm-lib.sh
    source "$( dirname "${BASH_SOURCE[0]}" )/preflight-vm-lib.sh"
    if ! pin="$( pfv_pinned_version "${root}/pyproject.toml" claude-agent-sdk )"; then
        _cli_parity_say warn "${root}/pyproject.toml names no single claude-agent-sdk pin, so ${container} was not compared"; return 0
    fi
    image="$( docker exec "${container}" python -c 'import importlib.metadata as m; print( m.version( "claude-agent-sdk" ) )' 2>/dev/null || true )"
    if [[ -z "${image}" ]]; then _cli_parity_say warn "could not read claude-agent-sdk in ${container}"; return 0; fi
    if [[ "${image}" == "${pin}" ]]; then _cli_parity_say ok "${container} carries claude-agent-sdk ${pin}, the pinned version"; return 0; fi
    _cli_parity_say warn "${container} carries claude-agent-sdk ${image}, pyproject.toml pins ${pin}"
    printf "       remedy: %s\n" "$( claude_image_rebuild_steps "${container}" )"
    return 0
}

probe_claude_cli_parity() {
    local container="$1" host image lag
    host="$(claude --version 2>/dev/null | grep -oE '^[0-9]+\.[0-9]+\.[0-9]+')"
    image="$(docker exec "${container}" python -c 'from claude_agent_sdk._cli_version import __cli_version__ as v; print(v)' 2>/dev/null | grep -oE '^[0-9]+\.[0-9]+\.[0-9]+')"
    if [[ -z "${host}" || -z "${image}" ]]; then
        _cli_parity_say warn "could not read both Claude Code versions (host='${host}' image='${image}')"
        return 2
    fi
    lag="$(cli_version_lag "${host}" "${image}")"
    if (( lag > CLAUDE_CLI_MAX_LAG )); then
        _cli_parity_say warn "${container} bundles Claude Code ${image}, host runs ${host} (limit ${CLAUDE_CLI_MAX_LAG} releases)"
        printf "       remedy: bump claude-agent-sdk in pyproject.toml to the release whose _cli_version.py reads %s, uv lock, then %s\n" "${host}" "$( claude_image_rebuild_steps "${container}" )"
        return 1
    fi
    _cli_parity_say ok "${container} bundles Claude Code ${image}, host runs ${host}"
    return 0
}
