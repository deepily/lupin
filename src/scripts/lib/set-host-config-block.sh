#!/bin/bash
# Tell a host's cron jobs which settings block to read (row 4cd01b02).
#
# Usage: set-host-config-block.sh <compose file> [env file]
#
# The block is the one config_block_id the compose file gives the app server, so the jobs and the
# server read the same switches. It is written as LUPIN_HOST_CONFIG_BLOCK into ~/.lupin/cron.env,
# which cron-job.sh sources. Every other line of that file is kept, and the file ends mode 600.
#
# Exit: 0 written; 2 the compose file does not name exactly one usable block (nothing written).
set -euo pipefail

compose="${1:?usage: set-host-config-block.sh <compose file> [env file]}"
file="${2:-$HOME/.lupin/cron.env}"

blocks="$( grep -o 'config_block_id=[^" ]*' "$compose" || true )"
if [ "$( printf '%s' "$blocks" | grep -c . )" -ne 1 ]; then
    echo "set-host-config-block: $compose must name exactly one config_block_id (found: ${blocks:-none}); nothing written" >&2
    exit 2
fi
block="${blocks#config_block_id=}"
case "$block" in
    ""|*[!A-Za-z0-9:+_-]*) echo "set-host-config-block: unusable block name '$block'; nothing written" >&2; exit 2 ;;
esac

mkdir -p "$( dirname "$file" )"
new="$( mktemp "$file.XXXXXX" )"
trap 'rm -f "$new"' EXIT
if [ -e "$file" ]; then
    sed -E '/^[[:space:]]*(export[[:space:]]+)?LUPIN_HOST_CONFIG_BLOCK=/d' "$file" > "$new"
    # A last line with no newline would swallow the one appended below.
    [ -z "$( tail -c 1 "$new" )" ] || echo >> "$new"
fi
echo "export LUPIN_HOST_CONFIG_BLOCK=$block" >> "$new"
chmod 600 "$new"
mv "$new" "$file"
echo "set-host-config-block: $file now names $block"
