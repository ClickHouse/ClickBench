#!/usr/bin/env bash
# Exercise the deployed firewall in disposable namespaces with no external uplink.
set -euo pipefail
cd "$(dirname "$0")"

# The child sees only its own network, processes and named namespaces. When its
# PID 1 exits, the kernel also cleans up the test listeners and their networks.
unshare --user --map-root-user --net --mount --pid --fork --mount-proc bash -seu <<'TEST'
set -o pipefail
mount -t tmpfs tmpfs /run
ip link set lo up
sysctl -qw net.ipv4.ip_forward=1

# Simulate two guests and an uplink on the isolated host.
link_peer() {
    local peer=$1 dev=$2 subnet=$3
    ip netns add "$peer"
    ip link add "$dev" type veth peer name eth0 netns "$peer"
    ip addr add "$subnet.1/24" dev "$dev"
    ip link set "$dev" up
    ip -n "$peer" link set lo up
    ip -n "$peer" addr add "$subnet.2/24" dev eth0
    ip -n "$peer" link set eth0 up
    ip -n "$peer" route add default via "$subnet.1"
}
link_peer vm1 fc-tap-1 10.200.1
link_peer vm2 fc-tap-2 10.200.2
link_peer uplink wan 172.16.1
ip -n uplink addr add 169.254.169.254/32 dev lo
ip -n uplink addr add 192.0.2.1/32 dev lo
ip route add default via 172.16.1.2
iptables -A FORWARD -i fc-tap-1 -o wan -j ACCEPT

listen() {
    python3 -c '
import select, socket, sys
servers = [socket.create_server(("0.0.0.0", int(port))) for port in sys.argv[1:]]
print("ready", flush=True)
while True:
    for server in select.select(servers, [], [])[0]:
        server.accept()[0].close()
' "$@"
}
export -f listen
read -r ready < <(listen 22 8000 8080 8443)
read -r ready < <(ip netns exec vm2 bash -c 'listen 50080')
read -r ready < <(ip netns exec uplink bash -c 'listen 80')
read -r ready < <(python3 -c '
import socket
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    sock.bind(("0.0.0.0", 5353))
    print("ready", flush=True)
    while True:
        data, peer = sock.recvfrom(64)
        sock.sendto(data, peer)
')

check() {
    local expected=$1 address=$2 port=$3 result=0
    ip netns exec vm1 timeout 1 bash -c 'exec 3<>/dev/tcp/"$1"/"$2"' _ "$address" "$port" || result=$?
    echo "vm1 -> $address:$port expected $expected, got $result (0 connected, 124 timeout)"
    [[ $result == "$expected" ]]
}
connections() {
    check "$1" 10.200.1.1 22
    check "$1" 172.16.1.1 8000
    check "$1" 10.200.2.2 50080
    check "$1" 172.16.1.2 80
    check "$1" 169.254.169.254 80
    check 0 10.200.1.1 8080
    check 0 10.200.1.1 8443
    check 0 192.0.2.1 80
    timeout 2 bash -c 'exec 3<>/dev/tcp/10.200.2.2/50080'
    ip netns exec vm1 python3 -c '
import socket
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    sock.settimeout(2)
    sock.connect(("10.200.1.1", 5353))
    sock.send(b"dns")
    if sock.recv(64) != b"dns":
        raise SystemExit("unexpected UDP response")
'
}
connections 0
./fc-isolation.sh --apply
rules=$(iptables -S; ip6tables -S)
./fc-isolation.sh --apply
[[ $rules == "$(iptables -S; ip6tables -S)" ]]
ip6tables -C INPUT -i fc-tap+ -j FCISO-IN
ip6tables -C FORWARD -i fc-tap+ -j FCISO-FWD
connections 124
echo 'Firecracker isolation checks passed'
TEST
