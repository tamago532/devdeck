#!/bin/bash
# devdeck - SPDX-License-Identifier: GPL-3.0-or-later
# Keeps every devdeck-* Docker bridge (the AI sandbox, image builds and deployed apps) on the internet only:
# no home LAN, no host, no tailnet, no other containers. The one exception is devbox -> deployer API.
#
#   sudo ./host/firewall.sh install   install and start the devdeck-firewall service (re-applied at boot,
#                                     after Docker restarts and after tailscaled starts)
#   sudo ./host/firewall.sh apply     apply the rules once
#   sudo ./host/firewall.sh status    show the rules
#   sudo ./host/firewall.sh remove    remove the rules and the service
#
# Rules match the bridge interface (devdeck-box, devdeck-build, devdeck-app<N>), not source addresses, so a
# container can't slip out by forging its source IP. Needs iptables (the same one Docker uses).
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo: sudo $0 ${1:-install}"; exit 1; }
DIR=$(cd "$(dirname "$0")/.." && pwd)
SBIN=/usr/local/sbin/devdeck-firewall
UNIT=/etc/systemd/system/devdeck-firewall.service
TS_DROPIN=/etc/systemd/system/tailscaled.service.d/devdeck-firewall.conf

env_value() {  # env_value NAME DEFAULT  (reads .env without running it)
  local v
  v=$(grep -E "^$1=" "$DIR/.env" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"'"'" || true)
  echo "${v:-$2}"
}

write_rules_script() {
  local gateway; gateway=$(env_value BOX_GATEWAY 10.89.0.1)
  [[ "$gateway" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "BOX_GATEWAY in .env is not an IPv4 address"; exit 1; }
  cat > "$SBIN" <<EOF
#!/bin/sh
# Written by devdeck host/firewall.sh ($DIR). Safe to run again; "remove" takes the rules out.
GATEWAY=$gateway
EOF
  cat >> "$SBIN" <<'EOF'
PRIVATE="10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 169.254.0.0/16 224.0.0.0/4"

remove() {
  while iptables -C DOCKER-USER -j DEVDECK 2>/dev/null; do iptables -D DOCKER-USER -j DEVDECK; done
  while iptables -C INPUT -j DEVDECK-INPUT 2>/dev/null; do iptables -D INPUT -j DEVDECK-INPUT; done
  for c in DEVDECK DEVDECK-INPUT; do iptables -F "$c" 2>/dev/null; iptables -X "$c" 2>/dev/null; done
  return 0
}
[ "${1:-}" = remove ] && { remove; exit 0; }

# Docker creates DOCKER-USER when it starts; wait for it at boot
i=0
while ! iptables -L DOCKER-USER -n >/dev/null 2>&1; do
  i=$((i + 1)); [ $i -gt 60 ] && { echo "DOCKER-USER chain not found: is Docker running?"; exit 1; }; sleep 1
done

iptables -N DEVDECK 2>/dev/null || iptables -F DEVDECK
iptables -A DEVDECK -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN
# devbox may call the deployer API (published on the devbox network's gateway, DNATed to the deployer)
iptables -A DEVDECK -i devdeck-box -p tcp -m conntrack --ctorigdst "$GATEWAY" --ctorigdstport 8095 -j RETURN
for net in $PRIVATE; do iptables -A DEVDECK -i devdeck-+ -d "$net" -j DROP; done
iptables -A DEVDECK -j RETURN
iptables -C DOCKER-USER -j DEVDECK 2>/dev/null || iptables -I DOCKER-USER 1 -j DEVDECK

# Nothing on the host itself (ssh, web UIs...) is reachable from devdeck bridges
iptables -N DEVDECK-INPUT 2>/dev/null || iptables -F DEVDECK-INPUT
iptables -A DEVDECK-INPUT -i devdeck-+ -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN
iptables -A DEVDECK-INPUT -i devdeck-box -d "$GATEWAY" -p tcp --dport 8095 -j RETURN
iptables -A DEVDECK-INPUT -i devdeck-+ -j DROP
iptables -C INPUT -j DEVDECK-INPUT 2>/dev/null || iptables -I INPUT 1 -j DEVDECK-INPUT

# tailscaled on the host puts its own ACCEPT rule (ts-forward) first in FORWARD when it starts, which would let
# containers reach the tailnet; keep Docker's DOCKER-USER (and so DEVDECK) ahead of it.
if iptables -C FORWARD -j DOCKER-USER 2>/dev/null; then
  first=$(iptables -S FORWARD | sed -n 2p)
  if [ "$first" != "-A FORWARD -j DOCKER-USER" ]; then
    while iptables -C FORWARD -j DOCKER-USER 2>/dev/null; do iptables -D FORWARD -j DOCKER-USER; done
    iptables -I FORWARD 1 -j DOCKER-USER
  fi
fi
EOF
  chmod 755 "$SBIN"
}

case "${1:-install}" in
  install)
    command -v iptables >/dev/null || { echo "iptables not found"; exit 1; }
    write_rules_script
    cat > "$UNIT" <<EOF
[Unit]
Description=devdeck: keep the AI sandbox, builds and apps on the internet only
After=docker.service tailscaled.service
PartOf=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
# No ExecStop: with Docker's live-restore, containers can outlive a Docker stop and must stay confined
ExecStart=$SBIN

[Install]
WantedBy=multi-user.target docker.service
EOF
    if systemctl list-unit-files tailscaled.service >/dev/null 2>&1 && systemctl cat tailscaled.service >/dev/null 2>&1; then
      mkdir -p "$(dirname "$TS_DROPIN")"
      cat > "$TS_DROPIN" <<EOF
# Re-applies devdeck's container isolation after tailscaled adds its forwarding rule
[Service]
ExecStartPost=-/bin/sh -c 'sleep 5; $SBIN'
EOF
    fi
    systemctl daemon-reload
    systemctl enable devdeck-firewall.service >/dev/null
    systemctl restart devdeck-firewall.service
    echo "devdeck-firewall is installed and running."
    iptables -S DEVDECK
    ;;
  apply) write_rules_script; "$SBIN"; iptables -S DEVDECK ;;
  status)
    systemctl is-active devdeck-firewall.service || true
    iptables -S DEVDECK 2>/dev/null || echo "DEVDECK chain: not present"
    iptables -S DEVDECK-INPUT 2>/dev/null || true
    iptables -S FORWARD | head -3
    ;;
  remove)
    systemctl disable --now devdeck-firewall.service 2>/dev/null || true
    [ -x "$SBIN" ] && "$SBIN" remove
    rm -f "$UNIT" "$TS_DROPIN" "$SBIN"
    systemctl daemon-reload
    echo "Removed. devdeck's containers are no longer confined: stop them (./devdeck.sh down) unless you add your own rules."
    ;;
  *) sed -n '3,12p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
