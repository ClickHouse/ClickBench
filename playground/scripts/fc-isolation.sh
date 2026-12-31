#!/usr/bin/env bash
# fc-isolation.sh - isolate Firecracker microVMs (fc-tap* interfaces) on the
# ClickBench Playground host.
#
# What it enforces, for any traffic arriving from an fc-tap* interface:
#   FORWARD (VM -> elsewhere)
#     - VM -> another VM (fc-tap* -> fc-tap*)            DROP
#     - VM -> VPC / private / link-local / IMDS ranges    DROP
#     - VM -> public internet                             unchanged (the playground's
#                                                          own per-tap rules decide)
#   INPUT (VM -> this host)
#     - replies to host-initiated connections (agent :50080 etc.)   allowed
#     - tcp 8443 / 8080 (SNI proxy, REDIRECT targets), udp 5353 (dnsmasq)  allowed
#     - everything else (sshd, cupsd, API, 172.31.x host IP ...)    DROP
#   IPv6: all INPUT/FORWARD from fc-tap* dropped (VMs are IPv4-only).
#
# It only adds its own chains (FCISO-*) plus one jump at the top of INPUT and
# FORWARD. It never touches the playground's per-tap rules, and the
# playground's _strip_slot() cleanup cannot match these rules (they use the
# wildcard "fc-tap+", not a specific tap name).
#
# Usage (as root):
#   fc-isolation.sh              apply rules (idempotent)
#   fc-isolation.sh --install    install + enable the boot-time systemd unit, then apply
#   fc-isolation.sh --revert     remove all rules and disable/remove the systemd unit
#   fc-isolation.sh --status     show the rules with packet counters
#
# Dropped packets are logged (rate-limited) with the prefix "fciso-drop: ":
#   journalctl -k | grep fciso-drop
set -euo pipefail

TAP='fc-tap+'
SELF_DST=/usr/local/sbin/fc-isolation.sh
UNIT=fc-isolation.service
UNIT_PATH=/etc/systemd/system/$UNIT

C_FWD=FCISO-FWD
C_IN=FCISO-IN
C_DROP=FCISO-DROP

# Ports on the host that VMs legitimately reach (post-REDIRECT destination ports).
HOST_TCP_PORTS=(8443 8080)
HOST_UDP_PORTS=(5353)

# Destinations a VM must never reach via the host's uplink.
BLOCKED_V4=(
  0.0.0.0/8        # "this network"
  10.0.0.0/8       # RFC1918 (incl. other VMs' 10.200.x.x)
  100.64.0.0/10    # CGNAT
  127.0.0.0/8      # loopback
  169.254.0.0/16   # link-local: EC2 IMDS 169.254.169.254, Amazon DNS 169.254.169.253, NTP 169.254.169.123
  172.16.0.0/12    # RFC1918 (incl. this VPC 172.31.0.0/16 and docker0 172.17.0.0/16)
  192.0.0.0/24     # IETF protocol assignments
  192.168.0.0/16   # RFC1918
  198.18.0.0/15    # benchmarking
  224.0.0.0/4      # multicast
  240.0.0.0/4      # reserved + broadcast
)

IPT=(iptables -w)
IP6T=(ip6tables -w)

die() { echo "fc-isolation: $*" >&2; exit 1; }
[[ $EUID -eq 0 ]] || die "must run as root (use sudo)"

# Remove every copy of a jump rule, then flush + delete our chains.
revert_family() {   # <iptables|ip6tables>
  local -a c=("$1" -w)
  local parent chain
  for pair in "FORWARD:$C_FWD" "INPUT:$C_IN"; do
    parent=${pair%%:*}; chain=${pair#*:}
    while "${c[@]}" -C "$parent" -i "$TAP" -j "$chain" 2>/dev/null; do
      "${c[@]}" -D "$parent" -i "$TAP" -j "$chain"
    done
  done
  for chain in "$C_FWD" "$C_IN" "$C_DROP"; do
    if "${c[@]}" -n -L "$chain" >/dev/null 2>&1; then
      "${c[@]}" -F "$chain"
      "${c[@]}" -X "$chain"
    fi
  done
}

revert_rules() {
  revert_family iptables
  revert_family ip6tables
}

apply_rules() {
  revert_rules   # start clean so re-running is idempotent

  # ---------------- IPv4 ----------------
  "${IPT[@]}" -N "$C_DROP"
  "${IPT[@]}" -A "$C_DROP" -m limit --limit 10/min --limit-burst 20 \
      -j LOG --log-prefix "fciso-drop: " --log-level warning
  "${IPT[@]}" -A "$C_DROP" -j DROP

  # FORWARD: traffic from a VM going anywhere but this host.
  "${IPT[@]}" -N "$C_FWD"
  "${IPT[@]}" -A "$C_FWD" -o "$TAP" -m comment --comment "fciso: vm-to-vm" -j "$C_DROP"
  for cidr in "${BLOCKED_V4[@]}"; do
    "${IPT[@]}" -A "$C_FWD" -d "$cidr" -m comment --comment "fciso: no-private" -j "$C_DROP"
  done
  "${IPT[@]}" -A "$C_FWD" -j RETURN   # public internet: leave to the playground's per-tap rules

  # INPUT: traffic from a VM addressed to this host (any of its IPs).
  "${IPT[@]}" -N "$C_IN"
  "${IPT[@]}" -A "$C_IN" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
  for p in "${HOST_TCP_PORTS[@]}"; do
    "${IPT[@]}" -A "$C_IN" -p tcp --dport "$p" -m comment --comment "fciso: sni-proxy" -j RETURN
  done
  for p in "${HOST_UDP_PORTS[@]}"; do
    "${IPT[@]}" -A "$C_IN" -p udp --dport "$p" -m comment --comment "fciso: vm-dns" -j RETURN
  done
  "${IPT[@]}" -A "$C_IN" -m comment --comment "fciso: no-host-access" -j "$C_DROP"

  # Jumps go to position 1 so they run before any ACCEPT the playground appends.
  "${IPT[@]}" -I FORWARD 1 -i "$TAP" -j "$C_FWD"
  "${IPT[@]}" -I INPUT   1 -i "$TAP" -j "$C_IN"

  # ---------------- IPv6 ----------------
  "${IP6T[@]}" -N "$C_DROP"
  "${IP6T[@]}" -A "$C_DROP" -m limit --limit 10/min --limit-burst 20 \
      -j LOG --log-prefix "fciso-drop: " --log-level warning
  "${IP6T[@]}" -A "$C_DROP" -j DROP
  "${IP6T[@]}" -N "$C_FWD"
  "${IP6T[@]}" -A "$C_FWD" -j "$C_DROP"
  "${IP6T[@]}" -N "$C_IN"
  "${IP6T[@]}" -A "$C_IN" -j "$C_DROP"
  "${IP6T[@]}" -I FORWARD 1 -i "$TAP" -j "$C_FWD"
  "${IP6T[@]}" -I INPUT   1 -i "$TAP" -j "$C_IN"

  echo "fc-isolation: rules applied"
}

install_unit() {
  if [[ "$(readlink -f "$0")" != "$SELF_DST" ]]; then
    install -m 0755 "$0" "$SELF_DST"
  fi
  cat > "$UNIT_PATH" <<EOF
[Unit]
Description=Isolate Firecracker microVMs (fc-tap*) from VPC, IMDS, host and each other
DefaultDependencies=no
After=local-fs.target
Wants=network-pre.target
Before=network-pre.target docker.service clickbench-playground.service shutdown.target
Conflicts=shutdown.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$SELF_DST

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable "$UNIT" >/dev/null
  echo "fc-isolation: installed $UNIT_PATH (enabled at boot)"
}

uninstall_unit() {
  if [[ -f $UNIT_PATH ]]; then
    systemctl disable "$UNIT" >/dev/null 2>&1 || true
    # 'stop' just clears RemainAfterExit state; rules are already removed.
    systemctl stop "$UNIT" >/dev/null 2>&1 || true
    rm -f "$UNIT_PATH"
    systemctl daemon-reload
    echo "fc-isolation: removed $UNIT_PATH"
  fi
}

status() {
  local f ch
  for f in iptables ip6tables; do
    echo "=== $f ==="
    "$f" -w -n -v --line-numbers -L INPUT   | sed -n '1,4p'
    "$f" -w -n -v --line-numbers -L FORWARD | sed -n '1,4p'
    for ch in "$C_IN" "$C_FWD" "$C_DROP"; do
      "$f" -w -n -v -L "$ch" 2>/dev/null || echo "(chain $ch not present)"
    done
  done
  echo "=== systemd ==="
  systemctl is-enabled "$UNIT" 2>/dev/null || echo "$UNIT not installed"
}

case "${1:-}" in
  ""|--apply) apply_rules ;;
  --install)  install_unit; apply_rules ;;
  --revert)   revert_rules; uninstall_unit; echo "fc-isolation: rules removed" ;;
  --status)   status ;;
  -h|--help)  sed -n '2,30p' "$0" ;;
  *)          die "unknown option: $1 (try --help)" ;;
esac
