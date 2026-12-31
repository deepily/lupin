#!/usr/bin/env bash
# build-explainer-preview.sh — esbuild driver for the process explainer's preview viewer (/app/explainers/preview).
#
# Row 9993fe2e, step 5.2. The same standalone pattern as build-doc-podcast.sh: its own .ts tree
# (src/lupin_app/static/js/multiplexer/explainerPreview/) compiled to its own dist folder, loaded by the page
# through a plain <script type="module"> tag, independent of the multiplexer bundle.
#
# Modes:
#   bash src/scripts/build-explainer-preview.sh           # production: minified + sourcemap + content-hashed copy
#   bash src/scripts/build-explainer-preview.sh --watch   # dev: rebuilds on .ts changes
#
# Outputs (production):
#   src/lupin_app/static/dist/explainer-preview/explainer-preview.js          — stable filename
#   src/lupin_app/static/dist/explainer-preview/explainer-preview.js.map      — sourcemap sibling
#   src/lupin_app/static/dist/explainer-preview/explainer-preview.<hash>.js   — content-hashed copy (cache-bust target)
#   src/lupin_app/static/dist/explainer-preview/manifest.json                 — { "explainer-preview.js": "explainer-preview.<hash>.js" }

set -euo pipefail

# Resolve project root from this script's location (src/scripts/build-explainer-preview.sh → ../..).
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
PROJECT_ROOT="$( cd "$SCRIPT_DIR/../.." && pwd )"
cd "$PROJECT_ROOT"

ENTRY="src/lupin_app/static/js/multiplexer/explainerPreview/boot.ts"
OUTDIR="src/lupin_app/static/dist/explainer-preview"
OUTFILE="$OUTDIR/explainer-preview.js"

ESBUILD="$PROJECT_ROOT/node_modules/.bin/esbuild"

if [ ! -x "$ESBUILD" ]; then
  echo "build-explainer-preview: esbuild binary not found at $ESBUILD" >&2
  echo "  Run: npm install (from project root)" >&2
  exit 2
fi

if [ ! -f "$ENTRY" ]; then
  echo "build-explainer-preview: entry not found: $ENTRY" >&2
  exit 2
fi

mkdir -p "$OUTDIR"

WATCH_FLAG="${1:-}"
if [ "$WATCH_FLAG" = "--watch" ]; then
  echo "build-explainer-preview: dev mode (--watch=forever); rebuilding on changes to $ENTRY ..."
  exec "$ESBUILD" \
    "$ENTRY" \
    --bundle \
    --format=esm \
    --target=es2022 \
    --platform=browser \
    --sourcemap \
    --outfile="$OUTFILE" \
    --log-level=info \
    --watch=forever
fi

echo "build-explainer-preview: production build → $OUTFILE"
"$ESBUILD" \
  "$ENTRY" \
  --bundle \
  --format=esm \
  --target=es2022 \
  --platform=browser \
  --minify \
  --keep-names \
  --sourcemap \
  --outfile="$OUTFILE" \
  --log-level=warning

# Compute a short content hash of the bundled output and emit a hashed copy + manifest.
HASH="$( sha256sum "$OUTFILE" | awk '{print substr($1, 1, 12)}' )"
HASHED_NAME="explainer-preview.${HASH}.js"
HASHED_PATH="$OUTDIR/$HASHED_NAME"

cp "$OUTFILE" "$HASHED_PATH"

cat > "$OUTDIR/manifest.json" <<EOF
{
  "explainer-preview.js" : "${HASHED_NAME}",
  "hash"         : "${HASH}",
  "built"        : "$( date -u +%Y-%m-%dT%H:%M:%SZ )"
}
EOF

SIZE="$( stat -c%s "$OUTFILE" )"
echo "build-explainer-preview: ✓ stable    $OUTFILE  (${SIZE} bytes)"
echo "build-explainer-preview: ✓ hashed    $HASHED_PATH"
echo "build-explainer-preview: ✓ manifest  $OUTDIR/manifest.json"
