#!/bin/bash
# devdeck - SPDX-License-Identifier: GPL-3.0-or-later
# ./devdeck.sh <command>
#   setup               create .env (asks for your Tailscale auth key without showing it) and the data folders
#   up                  build and start devdeck (needs the firewall: sudo ./host/firewall.sh install)
#   down                stop devdeck (deployed apps keep running)
#   status              containers, first-start setup progress and URLs
#   allow <ip> [name]   allow a tailnet device to open devdeck and the admin page
#   disallow <ip>       remove a device
#   devices             list allowed devices
#   logs [service]      follow logs (devbox, deployer, devdeck-ts, admin-ts)
#   shell               open a shell in devbox as dev
#   update              git pull, rebuild and restart
#   upgrade-ai          reinstall the newest Claude Code, Codex, Antigravity CLI and opencode inside devbox
set -euo pipefail
cd "$(dirname "$0")"
DEVICES=config/devbox/allowed-devices

die() { echo "$*" >&2; exit 1; }
compose() { docker compose "$@"; }
need_env() { [ -f .env ] || die "Run ./devdeck.sh setup first."; }

set_env() {  # set_env NAME VALUE  (replaces or appends the line in .env)
  local tmp; tmp=$(mktemp)
  grep -v -E "^$1=" .env > "$tmp" || true
  printf '%s=%s\n' "$1" "$2" >> "$tmp"
  cat "$tmp" > .env; rm -f "$tmp"
}
get_env() { grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- || true; }

tailnet() {
  compose exec -T admin-ts tailscale --socket /var/run/tailscale/tailscaled.sock status --json 2>/dev/null \
    | sed -n 's/.*"MagicDNSSuffix": *"\([^"]*\)".*/\1/p' | head -1
}

urls() {
  local tn; tn=$(tailnet)
  local host admin; host=$(get_env DEVDECK_HOSTNAME); admin=$(get_env ADMIN_HOSTNAME)
  if [ -n "$tn" ]; then
    echo "devdeck:    https://${host:-devdeck}.$tn/"
    echo "admin page: https://${admin:-devdeck-admin}.$tn/"
  else
    echo "Tailscale is not logged in yet (check: ./devdeck.sh logs admin-ts)."
  fi
}

cmd_setup() {
  command -v docker >/dev/null || die "Docker is not installed. See https://docs.docker.com/engine/install/"
  docker compose version >/dev/null 2>&1 || die "The Docker Compose plugin is missing (docker compose)."
  docker info >/dev/null 2>&1 || die "Can't talk to Docker. Add yourself to the docker group (then log in again) or fix the daemon."
  [ "$(id -u)" -ne 0 ] || die "Run setup as your normal user, not root (files are created as that user)."

  [ -f .env ] || { cp .env.example .env; chmod 600 .env; echo "Created .env"; }
  set_env DEVDECK_DIR "$PWD"
  set_env DEVDECK_UID "$(id -u)"
  set_env DEVDECK_GID "$(id -g)"
  set_env DOCKER_GID "$(stat -c %g /var/run/docker.sock)"
  [ -n "$(get_env DEPLOY_TOKEN)" ] || set_env DEPLOY_TOKEN "$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"
  if [ "$(get_env TZ)" = UTC ] || [ -z "$(get_env TZ)" ]; then
    tz=$(timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null || echo UTC)
    set_env TZ "${tz:-UTC}"
  fi
  if [ -z "$(get_env TS_AUTHKEY)" ]; then
    echo
    echo "Create a Tailscale auth key: https://login.tailscale.com/admin/settings/keys"
    echo "  - Reusable: ON (devdeck, its admin page and every deployed app join with it)"
    echo "  - Tags: optional (see README: tagged machines don't need key renewal)"
    read -r -s -p "Paste the auth key (input is hidden, empty = later): " key; echo
    if [ -n "$key" ]; then
      [[ "$key" == tskey-* ]] || die "That doesn't look like a Tailscale auth key (tskey-...). Nothing saved."
      set_env TS_AUTHKEY "$key"
    else
      echo "Skipped. Put TS_AUTHKEY=... in .env before ./devdeck.sh up."
    fi
  fi
  chmod 600 .env

  mkdir -p data/home data/apps data/builds data/deployer config/devbox
  [ -f "$DEVICES" ] || printf '# Tailnet addresses allowed to open devdeck and its admin page (one per line, # label)\n' > "$DEVICES"
  chmod 755 config config/devbox; chmod 644 "$DEVICES"

  # Warn about subnets that are already in use on this machine
  for var in BOX_SUBNET ADMIN_SUBNET BUILD_SUBNET; do
    net=$(get_env $var); net=${net%/*}; prefix=${net%.*}
    if ip -4 route 2>/dev/null | grep -v devdeck | grep -q "^${prefix//./\\.}\."; then
      echo "Warning: $var ($(get_env $var)) overlaps a network on this machine. Change it in .env."
    fi
  done

  echo
  echo "Next:"
  echo "  1. sudo ./host/firewall.sh install    (keeps the AI sandbox and apps off your LAN)"
  echo "  2. ./devdeck.sh up"
}

firewall_ok() { systemctl is-active --quiet devdeck-firewall.service 2>/dev/null; }

cmd_up() {
  need_env
  [ -n "$(get_env TS_AUTHKEY)" ] || die "TS_AUTHKEY is empty in .env. Run ./devdeck.sh setup again."
  if ! firewall_ok; then
    [ "${1:-}" = --no-firewall ] || die "The devdeck firewall is not running. Install it first: sudo ./host/firewall.sh install
(Without it the AIs could reach your home network. To start anyway: ./devdeck.sh up --no-firewall)"
    echo "Warning: starting without the devdeck firewall."
  fi
  compose up -d --build
  echo
  echo "Started. The first start installs the AI tools inside devbox (a few minutes)."
  sleep 5
  urls
  if [ "$(grep -cv '^\s*#' "$DEVICES" || true)" = 0 ]; then
    echo
    echo "No device is allowed yet. Open the devdeck URL on your phone or PC: the page shows the command"
    echo "to allow that device (./devdeck.sh allow <ip>)."
  fi
}

cmd_allow() {
  local ip=${1:-} label=${2:-}
  [[ "$ip" =~ ^100\.[0-9]+\.[0-9]+\.[0-9]+$ || "$ip" =~ ^fd7a: ]] || die "Usage: ./devdeck.sh allow <tailnet ip, 100.x.y.z> [name]"
  mkdir -p "$(dirname "$DEVICES")"; touch "$DEVICES"
  if grep -qE "^${ip//./\\.}([[:space:]]|#|$)" "$DEVICES"; then echo "$ip is already allowed."; return; fi
  label=${label//#/ }
  { cat "$DEVICES"; if [ -n "$label" ]; then echo "$ip  # $label"; else echo "$ip"; fi; } > "$DEVICES.tmp"
  mv "$DEVICES.tmp" "$DEVICES"; chmod 644 "$DEVICES"
  echo "Allowed $ip. Reload the page on that device."
}

cmd_disallow() {
  local ip=${1:?Usage: ./devdeck.sh disallow <ip>}
  grep -vE "^${ip//./\\.}([[:space:]]|#|$)" "$DEVICES" > "$DEVICES.tmp" || true
  mv "$DEVICES.tmp" "$DEVICES"; chmod 644 "$DEVICES"
  echo "Removed $ip."
}

cmd_status() {
  need_env
  compose ps
  echo
  if state=$(cat data/home/.local/share/devdeck/setup.json 2>/dev/null); then echo "AI tools setup: $state"; fi
  firewall_ok && echo "Firewall: active" || echo "Firewall: NOT active (sudo ./host/firewall.sh install)"
  urls
}

case "${1:-}" in
  setup) cmd_setup ;;
  up) shift; cmd_up "$@" ;;
  down) need_env; compose down ;;
  status) cmd_status ;;
  allow) shift; cmd_allow "$@" ;;
  disallow) shift; cmd_disallow "$@" ;;
  devices) grep -v '^\s*#' "$DEVICES" 2>/dev/null | grep . || echo "No devices allowed yet." ;;
  logs) need_env; shift; compose logs -f --tail 200 "$@" ;;
  shell) need_env; compose exec -u dev devbox bash -l ;;
  update)
    need_env
    git pull --ff-only
    compose build --pull
    compose up -d
    echo "Updated."
    ;;
  upgrade-ai) need_env; compose exec -u dev devbox /opt/devdeck/bin/devdeck-install --upgrade ;;
  *) sed -n '3,14p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
