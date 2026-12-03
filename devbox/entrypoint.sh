#!/bin/bash
# devdeck - SPDX-License-Identifier: GPL-3.0-or-later
# Prepares the persisted home on first start, then runs everything else as dev (devdeck-services).
set -e
HOME_DIR=/home/dev

if [ ! -f "$HOME_DIR/.bashrc" ]; then
  cp -rn /etc/skel/. "$HOME_DIR/"
fi
grep -q /opt/devdeck/bashrc.sh "$HOME_DIR/.bashrc" ||
  printf '\n# devdeck: tools on PATH, mise, MCP keys\n[ -f /opt/devdeck/bashrc.sh ] && . /opt/devdeck/bashrc.sh\n' >> "$HOME_DIR/.bashrc"
mkdir -p "$HOME_DIR/projects" "$HOME_DIR/.local/share/devdeck"
# Only the top level: a full chown -R on a large home would slow every start
chown dev:dev "$HOME_DIR" "$HOME_DIR/projects" "$HOME_DIR/.local" "$HOME_DIR/.local/share" "$HOME_DIR/.local/share/devdeck" "$HOME_DIR/.bashrc"
[ "$(stat -c %u "$HOME_DIR/.profile" 2>/dev/null)" = "$(id -u dev)" ] || chown -R dev:dev "$HOME_DIR"

exec runuser -u dev -- env HOME="$HOME_DIR" USER=dev SHELL=/bin/bash \
  DEPLOYER_URL="${DEPLOYER_URL:-}" DEPLOYER_TOKEN="${DEPLOYER_TOKEN:-}" \
  DEVDECK_HOSTNAME="${DEVDECK_HOSTNAME:-devdeck}" TZ="${TZ:-UTC}" LANG=C.UTF-8 \
  /opt/devdeck/bin/devdeck-services
