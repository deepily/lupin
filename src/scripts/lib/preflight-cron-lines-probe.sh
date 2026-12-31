#!/bin/bash
# Warn when a switched-on job has no crontab line on the dev host (row 65cf5aec, item 4), or when a line names a
# job the registry does not list (row 935b652a).
#
# A person installs cron lines, so this only reads and names the command.

# shellcheck source=preflight-vm-lib.sh
. "$( dirname "${BASH_SOURCE[0]}" )/preflight-vm-lib.sh"

# Requires:
#   - $1 = a checkout holding .venv; say_ok, say_warn and remedy come from the caller
# Ensures:
#   - says OK only when a check answered that nothing is missing or unlisted; every other answer warns
#   - installs nothing and always returns 0
probe_cron_lines() {
    local root="$1" said rc=0
    said="$( pfv_missing_cron_lines "$root/.venv/bin/python" "$root" )" || rc=$?
    case $rc in
        0) say_ok "every switched-on job has a crontab line" ;;
        1) say_warn "switched-on jobs with no crontab line: ${said#missing: }"
           remedy "a person runs, in the main checkout: cd $root && PYTHONPATH=src .venv/bin/python -m lupin_mcp.cron_generate --install" ;;
        *) say_warn "cannot tell which cron lines are missing: ${said#unknown: }" ;;
    esac
    rc=0
    said="$( pfv_unlisted_cron_lines "$root/.venv/bin/python" "$root" )" || rc=$?
    case $rc in
        0) say_ok "every crontab line names a job in the job list" ;;
        1) say_warn "crontab lines name jobs that are not in the job list: ${said#unlisted: }"
           remedy "a person removes or renames those lines: crontab -e" ;;
        *) say_warn "cannot tell whether crontab lines name listed jobs: ${said#unknown: }" ;;
    esac
    return 0
}
