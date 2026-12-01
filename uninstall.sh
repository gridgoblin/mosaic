#!/usr/bin/env bash
# Cleans up after mosaic, or uninstalls it. See RUNNING.md, "Cleaning up and uninstalling".
#
#   ./uninstall.sh clean          leftovers only: Python caches, build files, Qt's shader
#                                 cache, what interrupted test runs left behind
#   ./uninstall.sh                clean, and remove the virtualenv (.venv): mosaic and every
#                                 plugin installed in it. Settings and markers are kept.
#   ./uninstall.sh --settings     also the settings and the .env file
#   ./uninstall.sh --data         also the data: markers, and what plugins keep there
#   ./uninstall.sh --all          both
#
#   -n, --dry-run   only say what would be removed
#   -y, --yes       don't ask before removing
#
# Before removing settings or data, everything is saved in one archive in your home
# folder (~/mosaic-backup-<date>.tar.gz); nothing is removed if that fails.
# Source folders (this repository, the plugins' repositories) are never removed.

set -euo pipefail

ROOT=${MOSAIC_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}
CONFIG_DIR=${XDG_CONFIG_HOME:-$HOME/.config}/mosaic
DATA_DIR=${XDG_DATA_HOME:-$HOME/.local/share}/mosaic
CACHE_HOME=${XDG_CACHE_HOME:-$HOME/.cache}
TEMP=${TMPDIR:-/tmp}

mode=uninstall settings=0 data=0 dry=0 yes=0
for arg in "$@"; do
    case $arg in
        clean) mode=clean ;;
        --settings) settings=1 ;;
        --data) data=1 ;;
        --all) settings=1 data=1 ;;
        -n|--dry-run) dry=1 ;;
        -y|--yes) yes=1 ;;
        -h|--help) sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "uninstall.sh: unknown option $arg (see --help)" >&2; exit 2 ;;
    esac
done
if [[ $mode == clean && $((settings + data)) -gt 0 ]]; then
    echo "uninstall.sh: clean keeps settings and data; use --settings or --data without clean" >&2
    exit 2
fi
if ! grep -q '^name = "mosaic"$' "$ROOT/pyproject.toml" 2>/dev/null; then
    echo "uninstall.sh: $ROOT isn't mosaic's folder" >&2
    exit 1
fi

# What to remove

targets=()
add() { [[ -e $1 || -L $1 ]] && targets+=("$1") || true; }

# The source folders cleaned: mosaic's, and the plugins' repositories next to it.
sources=("$ROOT")
for folder in "$ROOT"/../mosaic-*/; do
    [[ -f $folder/pyproject.toml && -d $folder/.git ]] && sources+=("$(cd "$folder" && pwd)")
done
for source in "${sources[@]}"; do
    while IFS= read -r -d '' found; do add "$found"; done < <(
        find "$source" -path "$source/.venv" -prune -o -path "$source/.git" -prune -o \
            \( -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache -o -name '*.egg-info' \) \
            -type d -print0 -prune
    )
    add "$source/build"
    add "$source/dist"
done
add "$CACHE_HOME/mosaic"        # Qt's shader cache
add "$CACHE_HOME/mosaic-tests"  # the same, from test runs before they had their own

# Interrupted test runs: their hidden compositor, and their temporary folder. Only when
# no test run is going on.
stray_compositors=()
tests_running=0
while read -r pid display; do
    owner=${display#mosaic-tests-}
    if [[ $owner =~ ^[0-9]+$ ]] && kill -0 "$owner" 2>/dev/null; then
        tests_running=1
    else
        stray_compositors+=("$pid")
    fi
done < <(pgrep -u "$(id -u)" -a mutter 2>/dev/null |
         sed -n 's/^\([0-9]*\) .*--wayland-display \(mosaic-tests-[^ ]*\).*/\1 \2/p')
if [[ $tests_running == 0 ]]; then
    for folder in "$TEMP"/mosaic-tests-*; do
        [[ -d $folder && -O $folder ]] && add "$folder"
    done
fi

[[ $mode == uninstall ]] && add "$ROOT/.venv"

kept=()
saved=()
if [[ $settings == 1 ]]; then
    for file in "$CONFIG_DIR"/mosaic.conf "$CONFIG_DIR"/mosaic.conf.* "$CONFIG_DIR"/mosaic.env "$CONFIG_DIR"/mosaic.env.*; do
        [[ -e $file ]] && { add "$file"; saved+=("$file"); }
    done
elif [[ $mode == uninstall ]]; then
    kept+=("settings: $CONFIG_DIR/mosaic.conf, mosaic.env (--settings removes them)")
fi
if [[ $data == 1 ]]; then
    [[ -e $DATA_DIR ]] && { add "$DATA_DIR"; saved+=("$DATA_DIR"); }
elif [[ $mode == uninstall ]]; then
    kept+=("data: $DATA_DIR, with the markers (--data removes it)")
fi

# Say it, ask, do it

if [[ ${#targets[@]} == 0 && ${#stray_compositors[@]} == 0 ]]; then
    echo "Nothing to remove."
else
    echo "To remove:"
    for target in "${targets[@]}"; do echo "  $target"; done
    for pid in "${stray_compositors[@]}"; do echo "  a test compositor left running (process $pid)"; done
fi
[[ $tests_running == 1 ]] && echo "(Tests are running: their temporary folders are left alone.)"
if [[ ${#kept[@]} -gt 0 ]]; then
    echo "Kept:"
    for line in "${kept[@]}"; do echo "  $line"; done
fi
archive="$HOME/mosaic-backup-$(date +%Y%m%d-%H%M%S).tar.gz"
[[ ${#saved[@]} -gt 0 ]] && echo "Settings and data are first saved in $archive"

if [[ $dry == 1 || (${#targets[@]} == 0 && ${#stray_compositors[@]} == 0) ]]; then
    exit 0
fi
if [[ $yes == 0 ]]; then
    read -r -p "Remove? [y/N] " answer
    [[ $answer == [yY]* ]] || { echo "Nothing removed."; exit 1; }
fi

if [[ ${#saved[@]} -gt 0 ]]; then
    # Paths relative to the home folder when they are in it, so the archive restores with
    # tar xzf <archive> -C ~
    relative=()
    for path in "${saved[@]}"; do relative+=("${path#"$HOME"/}"); done
    if ! (cd "$HOME" && tar czf "$archive" -- "${relative[@]}") || ! tar tzf "$archive" >/dev/null; then
        echo "uninstall.sh: couldn't save $archive: nothing removed" >&2
        rm -f "$archive"
        exit 1
    fi
    echo "Saved $archive (restore with: tar xzf $archive -C ~)"
fi

for pid in "${stray_compositors[@]}"; do kill "$pid" 2>/dev/null || true; done
for target in "${targets[@]}"; do rm -rf -- "$target"; done
rmdir "$CONFIG_DIR" 2>/dev/null || true  # only if left empty
echo "Done."
