#!/usr/bin/env bash
# Install (or remove) the InkyPi auto-update timer.
#
#   sudo bash install/autoupdate/install.sh               # install / refresh, follow "main"
#   sudo bash install/autoupdate/install.sh --branch dev  # follow another branch
#   sudo bash install/autoupdate/install.sh --uninstall
#
# Logs:      journalctl -u inkypi-autoupdate
# Run now:   sudo systemctl start inkypi-autoupdate
# Next run:  systemctl list-timers inkypi-autoupdate.timer
set -euo pipefail

SCRIPT_DIR=$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_DIR=$(cd "$SCRIPT_DIR/../.." && pwd)
UNIT_DIR=/etc/systemd/system
BIN=/usr/local/bin/inkypi-autoupdate
DEFAULTS=/etc/default/inkypi-autoupdate
BRANCH=main
UNINSTALL=0

while [ $# -gt 0 ]; do
    case "$1" in
        --branch) BRANCH=$2; shift 2 ;;
        --uninstall) UNINSTALL=1; shift ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done

if [ "$(id -u)" != 0 ]; then
    echo "Please run with sudo." >&2
    exit 1
fi

if [ "$UNINSTALL" = 1 ]; then
    systemctl disable --now inkypi-autoupdate.timer 2>/dev/null || true
    rm -f "$UNIT_DIR/inkypi-autoupdate.service" "$UNIT_DIR/inkypi-autoupdate.timer" "$BIN" "$DEFAULTS"
    systemctl daemon-reload
    echo "InkyPi auto-update removed."
    exit 0
fi

chmod +x "$SCRIPT_DIR/inkypi-autoupdate.sh"
ln -sf "$SCRIPT_DIR/inkypi-autoupdate.sh" "$BIN"   # the script itself is updated by git pull

cat > "$DEFAULTS" <<EOF
# Settings for /usr/local/bin/inkypi-autoupdate (see the header of that script)
REPO_DIR=$REPO_DIR
BRANCH=$BRANCH
SERVICE=inkypi
HEALTH_URL=http://127.0.0.1/
HEALTH_WAIT=180
EOF

install -m 644 "$SCRIPT_DIR/inkypi-autoupdate.service" "$UNIT_DIR/"
install -m 644 "$SCRIPT_DIR/inkypi-autoupdate.timer" "$UNIT_DIR/"
systemctl daemon-reload
systemctl enable --now inkypi-autoupdate.timer

echo "InkyPi auto-update installed: following '$BRANCH' in $REPO_DIR every 15 minutes."
systemctl list-timers inkypi-autoupdate.timer --no-pager | head -3
