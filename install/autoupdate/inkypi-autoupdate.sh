#!/usr/bin/env bash
# InkyPi auto-update: fast-forward the checkout to origin/<branch>, restart, check health, roll back on failure.
#
# Run by inkypi-autoupdate.service (as root, from a systemd timer). Settings come from
# /etc/default/inkypi-autoupdate (written by install.sh in this folder):
#   REPO_DIR     path of the git checkout             (default: two levels above this script)
#   BRANCH       branch to follow                      (default: main)
#   SERVICE      systemd service to restart            (default: inkypi)
#   HEALTH_URL   URL that must answer 200 after restart (default: http://127.0.0.1/)
#   HEALTH_WAIT  seconds to wait for it                 (default: 180)
#
# Options: --dry-run  report what would happen; only `git fetch` runs (works without root)
#          --force    update even if the frame is busy refreshing
#
# Safety rules:
#   * only fast-forwards: local commits or edits to tracked files stop the update
#   * waits while the e-ink screen is refreshing (PWA job in progress)
#   * runs install/update.sh only when dependencies or the service file changed
#   * if the app does not come back healthy, resets to the previous commit, restarts,
#     and remembers the bad commit so it is not retried until a newer one is pushed
#   * writes the outcome to src/config/autoupdate.json (shown in the PWA)

set -uo pipefail

SCRIPT_DIR=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")   # follows the /usr/local/bin symlink
[ -r /etc/default/inkypi-autoupdate ] && . /etc/default/inkypi-autoupdate

REPO_DIR=${REPO_DIR:-$(cd "$SCRIPT_DIR/../.." && pwd)}
BRANCH=${BRANCH:-main}
SERVICE=${SERVICE:-inkypi}
HEALTH_URL=${HEALTH_URL:-http://127.0.0.1/}
HEALTH_WAIT=${HEALTH_WAIT:-180}
STATUS_URL=${STATUS_URL:-http://127.0.0.1/api/v1/status}
STATE_FILE="$REPO_DIR/src/config/autoupdate.json"
# root and non-root (--dry-run) runs use separate locks: in sticky dirs like /run/lock or /tmp,
# Debian's fs.protected_regular stops even root from opening a file another user created.
if [ "$(id -u)" = 0 ]; then
    LOCK_FILE=${LOCK_FILE:-/run/inkypi-autoupdate.lock}
else
    LOCK_FILE=${LOCK_FILE:-/tmp/inkypi-autoupdate-$(id -un).lock}
fi

DRY_RUN=0
FORCE=0
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        --force) FORCE=1 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

log() { echo "[autoupdate] $*"; }

REPO_USER=$(stat -c %U "$REPO_DIR")

# git runs as the owner of the checkout, so files keep their owner and git's
# "dubious ownership" protection is not triggered.
as_owner() {
    if [ "$(id -un)" = "$REPO_USER" ]; then
        "$@"
    else
        runuser -u "$REPO_USER" -- "$@"
    fi
}
git_() { as_owner git -C "$REPO_DIR" "$@"; }

json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }

# Remember the outcome; BAD_COMMIT survives until a newer commit is deployed.
write_state() {   # result message [commit]
    local result=$1 message=$2 commit=${3:-$(git_ rev-parse HEAD 2>/dev/null)}
    local bad=${BAD_COMMIT:-}
    [ "$DRY_RUN" = 1 ] && return
    cat > "$STATE_FILE.tmp" <<EOF
{
  "result": "$result",
  "message": "$(json_escape "$message")",
  "commit": "$commit",
  "branch": "$BRANCH",
  "bad_commit": "$bad",
  "time": "$(date -Iseconds)"
}
EOF
    mv "$STATE_FILE.tmp" "$STATE_FILE"
    chown "$REPO_USER": "$STATE_FILE" 2>/dev/null || true
}

previous_bad_commit() {
    [ -r "$STATE_FILE" ] && sed -n 's/.*"bad_commit": "\([0-9a-f]*\)".*/\1/p' "$STATE_FILE" | head -1
}

healthy() {
    local deadline=$((SECONDS + HEALTH_WAIT))
    while [ $SECONDS -lt $deadline ]; do
        if systemctl is-active --quiet "$SERVICE" &&
           [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$HEALTH_URL")" = 200 ]; then
            return 0
        fi
        sleep 5
    done
    return 1
}

frame_busy() {
    curl -s --max-time 10 "$STATUS_URL" | grep -q '"state": *"processing"'
}

needs_full_update() {   # old new
    git_ diff --name-only "$1" "$2" -- install/requirements.txt install/debian-requirements.txt \
        install/inkypi.service install/inkypi install/cli install/update_vendors.sh | grep -q .
}

restart() {
    if [ "$FULL_UPDATE" = 1 ]; then
        log "dependencies or service file changed: running install/update.sh"
        TERM=dumb bash "$REPO_DIR/install/update.sh" || log "update.sh reported an error (continuing to health check)"
    else
        systemctl restart "$SERVICE"
    fi
}

# ---------------------------------------------------------------------------

if ! { exec 9>"$LOCK_FILE"; } 2>/dev/null; then
    log "cannot open lock file $LOCK_FILE"
    exit 1
fi
if ! flock -n 9; then
    log "another update is running, skipping"
    exit 0
fi

if [ "$DRY_RUN" = 0 ] && [ "$(id -u)" != 0 ]; then
    echo "Run as root (or use --dry-run)." >&2
    exit 1
fi

BAD_COMMIT=$(previous_bad_commit)

if ! git_ fetch --quiet origin "$BRANCH"; then
    log "git fetch failed (offline?), will retry later"
    exit 0
fi

CURRENT_BRANCH=$(git_ rev-parse --abbrev-ref HEAD)
OLD=$(git_ rev-parse HEAD)
NEW=$(git_ rev-parse "origin/$BRANCH")

if [ "$CURRENT_BRANCH" != "$BRANCH" ]; then
    log "checkout is on '$CURRENT_BRANCH', not '$BRANCH': leaving it alone"
    exit 0
fi
if [ "$OLD" = "$NEW" ]; then
    log "up to date ($(git_ rev-parse --short HEAD))"
    exit 0
fi
if [ -n "$BAD_COMMIT" ] && [ "$NEW" = "$BAD_COMMIT" ]; then
    log "origin/$BRANCH is ${NEW:0:7}, which failed before; waiting for a newer commit"
    exit 0
fi
if ! git_ merge-base --is-ancestor "$OLD" "$NEW"; then
    log "local commits not on origin/$BRANCH: not a fast-forward, leaving it alone"
    write_state "blocked" "Mise à jour bloquée : le Pi a des commits locaux absents de GitHub." "$OLD"
    exit 0
fi
if ! git_ diff --quiet HEAD; then
    log "tracked files were edited on the Pi: leaving it alone"
    write_state "blocked" "Mise à jour bloquée : des fichiers suivis ont été modifiés sur le Pi." "$OLD"
    exit 0
fi
if [ "$FORCE" = 0 ] && frame_busy; then
    log "the frame is refreshing, will retry later"
    exit 0
fi

FULL_UPDATE=0
needs_full_update "$OLD" "$NEW" && FULL_UPDATE=1

log "updating ${OLD:0:7} -> ${NEW:0:7} ($(git_ rev-list --count "$OLD..$NEW") commit(s), full update: $FULL_UPDATE)"
git_ log --oneline "$OLD..$NEW" | sed 's/^/[autoupdate]   /'

if [ "$DRY_RUN" = 1 ]; then
    log "dry run: nothing changed"
    exit 0
fi

if ! git_ merge --ff-only --quiet "$NEW"; then
    log "fast-forward failed"
    write_state "failed" "La récupération du code a échoué." "$OLD"
    exit 1
fi

restart
if healthy; then
    BAD_COMMIT=""
    log "update OK, $SERVICE is healthy on ${NEW:0:7}"
    write_state "ok" "Mise à jour ${NEW:0:7} installée." "$NEW"
    exit 0
fi

log "$SERVICE is not healthy after the update: rolling back to ${OLD:0:7}"
journalctl -u "$SERVICE" -n 30 --no-pager | sed 's/^/[autoupdate]   /'
git_ reset --hard --quiet "$OLD"
restart
BAD_COMMIT=$NEW
if healthy; then
    log "rolled back to ${OLD:0:7}"
    write_state "rolled_back" "La version ${NEW:0:7} ne démarrait pas : retour à ${OLD:0:7}." "$OLD"
else
    log "still unhealthy after rollback, manual check needed"
    write_state "failed" "InkyPi ne redémarre pas, même après retour à ${OLD:0:7}. Vérification manuelle nécessaire." "$OLD"
fi
exit 1
