#!/bin/bash
# deploy-remote.sh — push committed tool + private Hub snapshots over SSH
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
source "$SCRIPT_DIR/lib.sh"

SSH_BIN="${AGENT_SYNC_SSH_BIN:-ssh}"
HOST="${1:-}"
APPLY=false

usage() {
    cat <<'EOF'
Usage: agent-sync deploy HOST [--apply]

Without --apply, run a read-only SSH preflight. With --apply, stream the
committed agent-sync and Agent Hub snapshots to HOST, preserve the previous
remote copies under ~/.local/state/agent-sync/remote-backups/, run
structural synchronization, and report runtime health separately.
EOF
}

[ -n "$HOST" ] || { usage >&2; exit 1; }
case "$HOST" in
    -*|*[!A-Za-z0-9._@:-]*)
        echo "Invalid SSH host: $HOST" >&2
        exit 1
        ;;
esac
shift
while [ $# -gt 0 ]; do
    case "$1" in
        --apply) APPLY=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *)
            echo "Unknown deploy option: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

ssh_remote() {
    "$SSH_BIN" \
        -o BatchMode=yes \
        -o ConnectTimeout="${AGENT_SYNC_SSH_TIMEOUT:-10}" \
        "$HOST" "$@"
}

require_committed_repo() {
    local directory="$1" label="$2"
    if ! git -C "$directory" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        echo "$label is not a git repository: $directory" >&2
        exit 1
    fi
    if [ -n "$(git -C "$directory" status --porcelain)" ]; then
        echo "$label has uncommitted changes: $directory" >&2
        exit 1
    fi
}

require_committed_repo "$SYNC_HOME" "agent-sync"
require_committed_repo "$HUB_ROOT" "Agent Hub"

if ! $APPLY; then
    echo "Preflight only — no remote files will be changed."
    ssh_remote '
set -eu
printf "Host: "
hostname
printf "agent-sync: "
if [ -f "$HOME/.local/share/agent-sync/VERSION" ]; then
    cat "$HOME/.local/share/agent-sync/VERSION"
else
    printf "not installed\n"
fi
printf "Hub: "
if [ -f "$HOME/.config/agent-hub/manifest.yaml" ]; then
    printf "present\n"
else
    printf "not installed\n"
fi
'
    echo "Apply with: agent-sync deploy $HOST --apply"
    exit 0
fi

LOCAL_TMP=$(mktemp -d "${TMPDIR:-/tmp}/agent-sync-deploy.XXXXXX")
trap 'rm -rf "$LOCAL_TMP"' EXIT
RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$"
REMOTE_STAGE="/tmp/agent-sync-deploy-$RUN_ID"
TOOL_SHA=$(git -C "$SYNC_HOME" rev-parse HEAD)
HUB_SHA=$(git -C "$HUB_ROOT" rev-parse HEAD)

git -C "$SYNC_HOME" archive --format=tar -o "$LOCAL_TMP/tool.tar" HEAD
git -C "$HUB_ROOT" archive --format=tar -o "$LOCAL_TMP/hub.tar" HEAD

echo "Staging committed agent-sync snapshot on $HOST ..."
ssh_remote \
    "set -eu; umask 077; mkdir -p '$REMOTE_STAGE/tool'; tar -xf - -C '$REMOTE_STAGE/tool'" \
    < "$LOCAL_TMP/tool.tar"

echo "Staging committed Agent Hub snapshot on $HOST ..."
ssh_remote \
    "set -eu; umask 077; mkdir -p '$REMOTE_STAGE/hub'; tar -xf - -C '$REMOTE_STAGE/hub'" \
    < "$LOCAL_TMP/hub.tar"

echo "Activating snapshots and synchronizing remote Agents ..."
ssh_remote \
    "env AGENT_SYNC_REMOTE_STAGE='$REMOTE_STAGE' AGENT_SYNC_REMOTE_RUN='$RUN_ID' AGENT_SYNC_TOOL_SHA='$TOOL_SHA' AGENT_SYNC_HUB_SHA='$HUB_SHA' bash -s" \
    <<'REMOTE_SCRIPT'
set -eu

tool="$HOME/.local/share/agent-sync"
hub="$HOME/.config/agent-hub"
stage="$AGENT_SYNC_REMOTE_STAGE"
backup="$HOME/.local/state/agent-sync/remote-backups/$AGENT_SYNC_REMOTE_RUN"
state="$HOME/.local/state/agent-sync"
backed_up_tool=false
backed_up_hub=false
installed_tool=false
installed_hub=false
activation_started=false

restore_snapshot() {
    local name="$1" path="$2" backed_up="$3" installed="$4"
    if [ "$installed" = true ] && { [ -e "$path" ] || [ -L "$path" ]; }; then
        mv "$path" "$backup/failed-$name" || return 1
    fi
    if [ "$backed_up" = true ]; then
        if [ -e "$path" ] || [ -L "$path" ]; then
            printf "Cannot restore %s because the destination still exists\n" "$path" >&2
            return 1
        fi
        mkdir -p "$(dirname "$path")" && mv "$backup/$name" "$path" || return 1
    fi
}

rollback() {
    if [ "$activation_started" != true ]; then
        return
    fi
    local rollback_failed=false
    restore_snapshot tool "$tool" "$backed_up_tool" "$installed_tool" || rollback_failed=true
    restore_snapshot hub "$hub" "$backed_up_hub" "$installed_hub" || rollback_failed=true
    if $rollback_failed; then
        printf "Remote activation failed and rollback was incomplete. Check %s\n" "$backup" >&2
    else
        printf "Remote activation failed; previous snapshots restored from %s\n" "$backup" >&2
    fi
}
trap rollback EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

test -x "$stage/tool/bin/agent-sync"
test -f "$stage/hub/manifest.yaml"
mkdir -p "$backup" "$(dirname "$tool")" "$(dirname "$hub")" "$state"
activation_started=true
if [ -e "$tool" ] || [ -L "$tool" ]; then
    mv "$tool" "$backup/tool"
    backed_up_tool=true
fi
if [ -e "$hub" ] || [ -L "$hub" ]; then
    mv "$hub" "$backup/hub"
    backed_up_hub=true
fi
mv "$stage/tool" "$tool"
installed_tool=true
mv "$stage/hub" "$hub"
installed_hub=true

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
if ! "$tool/bin/agent-sync" sync; then
    exit 1
fi

activation_started=false
trap - EXIT HUP INT TERM
{
    printf "tool_sha=%s\n" "$AGENT_SYNC_TOOL_SHA"
    printf "hub_sha=%s\n" "$AGENT_SYNC_HUB_SHA"
    printf "deployed_utc=%s\n" "$AGENT_SYNC_REMOTE_RUN"
} > "$state/last-remote-deploy"
rmdir "$stage" 2>/dev/null || true

/bin/zsh -lic '"$HOME/.local/share/agent-sync/bin/agent-sync" doctor --runtime' || true
printf "Backup: %s\n" "$backup"
REMOTE_SCRIPT

echo "Remote deployment completed: $HOST"
echo "  agent-sync: $TOOL_SHA"
echo "  Agent Hub:  $HUB_SHA"
