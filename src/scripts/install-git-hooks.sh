#!/usr/bin/env bash
#
# Install the two git hooks a checkout ships, as links.
#
#   pre-commit  ->  <chain folder>/pre-commit-chain.sh
#   pre-push    ->  <chain folder>/pre-push-chain.sh
#
# A hook lives in the git hooks folder, which git does not carry, so every fresh clone and
# every updated VM starts without one. `lupin-vm.sh deploy` runs this after the checkout.
#
# Usage:
#   src/scripts/install-git-hooks.sh              # make the two links; leave anything in the way
#   src/scripts/install-git-hooks.sh --replace    # move what is in the way to <name>.bak-<epoch>
#   src/scripts/install-git-hooks.sh --target DIR --chain-dir DIR
#       # another repository's hooks, linked to another chain folder (the code-health onboarding uses
#       # this for a registered repo, with the chain folder src/code_health/hooks of this checkout)
#   src/scripts/install-git-hooks.sh --remove --target DIR --chain-dir DIR
#       # take the two links out again (the code-health offboarding). Only a link to that chain folder, or to
#       # any checkout's code_health/hooks scripts, is removed; anything else is left and named.
#
# Exit codes:  0 both links right (--remove: nothing left to do)  ·  1 something was in the way or left  ·  2 could not run
#
# The two hook names and the two script names are fixed below. The repository and the folder
# the scripts come from default to the tree this script sits in, and only --target and
# --chain-dir change them. The environment is not consulted for either, and $LUPIN_ROOT is
# deliberately not consulted.
#
# A repository whose core.hooksPath names a folder it tracks keeps its hooks as its own files.
# This script refuses to write there (exit 1) and names the chain script that repository's own
# pre-commit should call, because a link in a tracked folder would change that repository's tree.
#
set -uo pipefail

# The real path first: reached through a link, the tree is the one the script lives in, not the link's folder.
SELF="$( readlink -f "${BASH_SOURCE[0]}" )"
ROOT="$( cd "$( dirname "$SELF" )/../.." && pwd )"

REPLACE=0
REMOVE=0
TARGET="$ROOT"
CHAIN_DIR="$ROOT/src/scripts"
while [ "$#" -gt 0 ]; do
    case "$1" in
        --replace)   REPLACE=1; shift ;;
        --remove)    REMOVE=1; shift ;;
        --target|--chain-dir)
            [ "$#" -ge 2 ] || { echo "install-git-hooks: $1 needs a folder" >&2; exit 2; }
            folder="$( cd "$2" 2>/dev/null && pwd )" || { echo "install-git-hooks: $1 names $2, which is not a folder. Nothing was changed." >&2; exit 2; }
            if [ "$1" = "--target" ]; then TARGET="$folder"; else CHAIN_DIR="$folder"; fi
            shift 2 ;;
        *)           echo "install-git-hooks: unknown argument '$1' (the options are --replace, --remove, --target DIR and --chain-dir DIR)" >&2; exit 2 ;;
    esac
done

HOOK_NAMES=( pre-commit pre-push )
HOOK_SCRIPTS=( pre-commit-chain.sh pre-push-chain.sh )

# 1. every chain script must exist before any link is made — no partial install.
for script in "${HOOK_SCRIPTS[@]}"; do
    if [ "$REMOVE" -eq 0 ] && [ ! -f "$CHAIN_DIR/$script" ]; then
        echo "install-git-hooks: REFUSED — $CHAIN_DIR has no $script, so the checkout predates the hook. Update the checkout first. Nothing was changed." >&2
        exit 2
    fi
done

# 2. the folder git itself runs hooks from (follows core.hooksPath).
# GIT_DIR and friends would move the folder, so they are dropped for this one lookup.
hooks_path="$( env -u GIT_DIR -u GIT_COMMON_DIR -u GIT_WORK_TREE -u GIT_CEILING_DIRECTORIES \
    git -c "safe.directory=$TARGET" -C "$TARGET" rev-parse --git-path hooks 2>/dev/null )" || hooks_path=""
if [ -z "$hooks_path" ]; then
    echo "install-git-hooks: $TARGET is not a git tree, so there is no hooks folder. Nothing was changed." >&2
    exit 2
fi
case "$hooks_path" in
    /*) HOOKS_DIR="$hooks_path" ;;
    *)  HOOKS_DIR="$TARGET/$hooks_path" ;;
esac

# 2b. a linked worktree shares the main checkout's hooks folder, so a link made from here would
# point every worktree's hooks at this one tree, and dangle once this tree is removed.
git_dir="$( env -u GIT_DIR -u GIT_COMMON_DIR -u GIT_WORK_TREE -u GIT_CEILING_DIRECTORIES \
    git -c "safe.directory=$TARGET" -C "$TARGET" rev-parse --absolute-git-dir 2>/dev/null )" || git_dir=""
common_dir="$( env -u GIT_DIR -u GIT_COMMON_DIR -u GIT_WORK_TREE -u GIT_CEILING_DIRECTORIES \
    git -c "safe.directory=$TARGET" -C "$TARGET" rev-parse --git-common-dir 2>/dev/null )" || common_dir=""
case "$common_dir" in /*) ;; *) common_dir="$TARGET/$common_dir" ;; esac
if [ "$( readlink -f "$git_dir" )" != "$( readlink -f "$common_dir" )" ]; then
    echo "install-git-hooks: REFUSED — $TARGET is a linked worktree, and its hooks folder is shared with the main checkout. Run this from the main checkout. Nothing was changed." >&2
    exit 2
fi

# 2b2. a hooks folder the repository tracks belongs to that repository: refuse before creating anything.
hooks_cfg="$( env -u GIT_DIR -u GIT_COMMON_DIR -u GIT_WORK_TREE -u GIT_CEILING_DIRECTORIES \
    git -c "safe.directory=$TARGET" -C "$TARGET" config --get core.hooksPath 2>/dev/null )" || hooks_cfg=""
if [ -n "$hooks_cfg" ] && [ -n "$( env -u GIT_DIR -u GIT_COMMON_DIR -u GIT_WORK_TREE -u GIT_CEILING_DIRECTORIES \
        git -c "safe.directory=$TARGET" -C "$TARGET" ls-files -- "$hooks_cfg" 2>/dev/null )" ]; then
    if [ "$REMOVE" -eq 1 ]; then
        echo "hooks: LEFT ALONE — core.hooksPath names $hooks_cfg, a folder this repository tracks. Take any call to $CHAIN_DIR/pre-commit-chain.sh out of its pre-commit by hand."
        exit 1
    fi
    echo "hooks: IN THE WAY — core.hooksPath names $hooks_cfg, a folder this repository tracks, so its hooks are its own files. Make its pre-commit call $CHAIN_DIR/pre-commit-chain.sh. Nothing was changed."
    exit 1
fi

# 2b3. --remove takes out only what an install made, and creates nothing.
if [ "$REMOVE" -eq 1 ]; then
    left=0
    for i in "${!HOOK_NAMES[@]}"; do
        name="${HOOK_NAMES[$i]}"; script="${HOOK_SCRIPTS[$i]}"; path="$HOOKS_DIR/$name"
        if [ ! -e "$path" ] && [ ! -L "$path" ]; then echo "$name: nothing to remove ($path)"; continue; fi
        if [ -L "$path" ] && { [ "$( readlink "$path" )" = "$CHAIN_DIR/$script" ] || [[ "$( readlink "$path" )" == */code_health/hooks/"$script" ]]; }; then
            rm "$path" || { echo "install-git-hooks: could not remove $path" >&2; exit 2; }
            echo "$name: removed $path"
        else
            echo "$name: LEFT ALONE — $path is not a link an install of this chain made"
            left=1
        fi
    done
    exit "$left"
fi

# 2c. only now create the folder, so a refused run creates nothing.
mkdir -p "$HOOKS_DIR" || { echo "install-git-hooks: could not create $HOOKS_DIR" >&2; exit 2; }

# 3. look before touching anything: a blocked hook without --replace stops the whole run.
blocked=0
for i in "${!HOOK_NAMES[@]}"; do
    name="${HOOK_NAMES[$i]}"; want="$CHAIN_DIR/${HOOK_SCRIPTS[$i]}"; path="$HOOKS_DIR/$name"
    if [ -e "$path" ] || [ -L "$path" ]; then
        if [ -L "$path" ] && [ "$( readlink -f "$path" )" = "$( readlink -f "$want" )" ]; then continue; fi
        if [ "$REPLACE" -eq 0 ]; then
            if [ -L "$path" ]; then
                echo "$name: IN THE WAY — a link to $( readlink "$path" ), not to $CHAIN_DIR/${HOOK_SCRIPTS[$i]} (re-run with --replace to move it aside)"
            else
                if [ -d "$path" ]; then kind="a directory"; elif [ -f "$path" ]; then kind="a regular file"; else kind="something that is neither a file nor a link"; fi
                echo "$name: IN THE WAY — $kind at $path (re-run with --replace to move it aside)"
            fi
            blocked=1
        fi
    fi
done
if [ "$blocked" -eq 1 ]; then
    echo "install-git-hooks: nothing was changed — fix what is in the way, or use --replace"
    exit 1
fi

# 4. make the links.
stamp="$( date +%s )"
for i in "${!HOOK_NAMES[@]}"; do
    name="${HOOK_NAMES[$i]}"; want="$CHAIN_DIR/${HOOK_SCRIPTS[$i]}"; path="$HOOKS_DIR/$name"
    if [ -L "$path" ] && [ "$( readlink -f "$path" )" = "$( readlink -f "$want" )" ]; then
        echo "$name: already there ($path)"
        continue
    fi
    if [ -e "$path" ] || [ -L "$path" ]; then
        mv "$path" "$path.bak-$stamp" || { echo "install-git-hooks: could not move $path aside" >&2; exit 2; }
        echo "$name: moved the old one aside to $path.bak-$stamp"
    fi
    ln -s "$want" "$path" || { echo "install-git-hooks: could not link $path" >&2; exit 2; }
    echo "$name: linked $path -> $want"
done
echo "install-git-hooks: both hooks are links to the scripts in $CHAIN_DIR ($HOOKS_DIR)"
exit 0
