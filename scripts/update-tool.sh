#!/bin/bash
# update-tool.sh — update agent-sync from git remote (and optionally hub)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
source "$SCRIPT_DIR/lib.sh"

CHECK_ONLY=false
WITH_HUB=false
RUN_SYNC=false
FORCE=false
AUTOMATIC=false

while [ $# -gt 0 ]; do
    case "$1" in
        --check) CHECK_ONLY=true; shift ;;
        --hub) WITH_HUB=true; shift ;;
        --sync) RUN_SYNC=true; shift ;;
        --force) FORCE=true; shift ;;
        --auto) AUTOMATIC=true; shift ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

read_version() {
    local f="$SYNC_HOME/VERSION"
    if [ -f "$f" ]; then
        tr -d '[:space:]' < "$f"
    else
        echo "unknown"
    fi
}

ensure_git_repo() {
    local dir="$1" label="$2"
    local worktree
    if ! worktree=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null); then
        echo "ERROR: $label is not a git repository: $dir" >&2
        exit 1
    fi
    if [ "$(cd "$dir" && pwd -P)" != "$(cd "$worktree" && pwd -P)" ]; then
        echo "ERROR: $label is not the root of its git worktree: $dir" >&2
        exit 1
    fi
}

update_one_repo() {
    local dir="$1" label="$2"
    local local_ref remote_ref ref branch tracking_remote="" remote=origin upstream=""

    ensure_git_repo "$dir" "$label"

    if branch=$(git -C "$dir" symbolic-ref --quiet --short HEAD); then
        tracking_remote=$(git -C "$dir" config --get "branch.$branch.remote" || true)
        case "$tracking_remote" in
            ""|.) ;;
            *) remote="$tracking_remote" ;;
        esac
    fi
    if ! git -C "$dir" remote get-url -- "$remote" >/dev/null 2>&1; then
        echo "ERROR: $label has no git remote '$remote'" >&2
        return 1
    fi

    echo "→ $label ($dir)"

    git -C "$dir" fetch --quiet -- "$remote" 2>/dev/null || {
        echo "  ERROR: fetch failed (offline?)" >&2
        return 1
    }

    local_ref=$(git -C "$dir" rev-parse HEAD)
    if [ "$remote" = "$tracking_remote" ]; then
        upstream=$(git -C "$dir" rev-parse --symbolic-full-name '@{u}' 2>/dev/null || true)
    fi
    for ref in "$upstream" "refs/remotes/$remote/"{HEAD,main,master}; do
        [ -n "$ref" ] || continue
        if remote_ref=$(git -C "$dir" rev-parse --verify "${ref}^{commit}" 2>/dev/null); then
            break
        fi
    done

    if [ -z "$remote_ref" ]; then
        echo "  ERROR: cannot determine remote HEAD" >&2
        return 1
    fi

    if [ "$local_ref" = "$remote_ref" ]; then
        echo "  up to date ($(git -C "$dir" log -1 --format='%h %s' HEAD))"
        return 0
    fi

    if git -C "$dir" merge-base --is-ancestor "$remote_ref" "$local_ref"; then
        echo "  up to date ($(git -C "$dir" log -1 --format='%h %s' HEAD); local commits ahead)"
        return 0
    fi

    if ! git -C "$dir" merge-base --is-ancestor "$local_ref" "$remote_ref"; then
        echo "  ERROR: cannot fast-forward to '$remote' because the branches have diverged" >&2
        return 1
    fi

    echo "  update available: $(git -C "$dir" log -1 --format='%h %s' HEAD) → $(git -C "$dir" log -1 --format='%h %s' "$remote_ref")"

    if $CHECK_ONLY; then
        UPDATE_FOUND=true
        return 0
    fi

    if ! git -C "$dir" diff --quiet || ! git -C "$dir" diff --cached --quiet; then
        if $FORCE; then
            echo "  WARN: local changes present; --force will stash them" >&2
            git -C "$dir" stash push -u -m "agent-sync update $(date +%Y%m%d-%H%M%S)" >/dev/null
        else
            echo "  ERROR: local changes in $dir — commit or stash first (or use --force)" >&2
            return 1
        fi
    fi

    git -C "$dir" merge --ff-only "$remote_ref" || return 1

    echo "  updated to $(git -C "$dir" log -1 --format='%h %s' HEAD)"
    UPDATE_FOUND=true
}

CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/agent-sync"
LAST_CHECK="$CACHE_DIR/last-update-check"
CHECK_INTERVAL_SEC=$((24 * 3600))

should_auto_check() {
    # Called when manifest has auto_update_check: true
    [ -f "$LAST_CHECK" ] || return 0
    local last now age
    last=$(cat "$LAST_CHECK" 2>/dev/null || true)
    [[ "$last" =~ ^[0-9]{1,12}$ ]] || return 0
    now=$(date +%s)
    age=$((now - 10#$last))
    [ "$age" -lt 0 ] || [ "$age" -ge "$CHECK_INTERVAL_SEC" ]
}

mark_checked() {
    mkdir -p "$CACHE_DIR"
    date +%s > "$LAST_CHECK"
}

manifest_auto_check() {
    [ -f "$MANIFEST" ] || return 1
    grep -qE '^auto_update_check:[[:space:]]*true' "$MANIFEST" 2>/dev/null
}

# --- main ---
if $AUTOMATIC && ! should_auto_check; then
    exit 0
fi
OLD_VER=$(read_version)
UPDATED=false
UPDATE_FOUND=false

echo "━━━ agent-sync update ━━━"
echo "Tool version: $OLD_VER"
echo "Tool path:    $SYNC_HOME"
echo ""

update_one_repo "$SYNC_HOME" "agent-sync tool"

if $WITH_HUB; then
    echo ""
    update_one_repo "$HUB_ROOT" "personal hub"
fi

NEW_VER=$(read_version)
if [ "$OLD_VER" != "$NEW_VER" ]; then
    echo ""
    echo "Version: $OLD_VER → $NEW_VER"
    UPDATED=true
fi

if ! $CHECK_ONLY && $RUN_SYNC && [ -d "$HUB_ROOT" ] && [ -f "$HUB_ROOT/manifest.yaml" ]; then
    echo ""
    echo "→ Re-syncing after update..."
    bash "$SCRIPT_DIR/sync-skills.sh" --method=symlink
    bash "$SCRIPT_DIR/sync-mcp.sh"
    bash "$SCRIPT_DIR/sync-rules.sh"
    bash "$SCRIPT_DIR/verify-all.sh"
fi

mark_checked

echo ""
if $CHECK_ONLY; then
    if $UPDATE_FOUND; then
        echo "Updates available. Run: agent-sync update"
        exit 2
    fi
    echo "Everything up to date."
elif $UPDATED || $UPDATE_FOUND; then
    echo "Update complete."
else
    echo "Already up to date."
fi
