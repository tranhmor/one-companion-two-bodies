"""List Go2 robots that answer on this computer's local networks (STA check).

Read-only: sends the fixed driver's own discovery query and prints the serial
numbers and IP addresses that reply. It does not connect to, log in to, or
command any robot, and does not change system network settings.

Why not the driver's scanner directly: when a VPN / proxy TUN (macOS `utun*`)
owns the multicast route, its query fails with "No route to host". Here the
same query is sent from each real IPv4 interface instead.

Usage (from the repository root):
    .venv-mac/bin/python -I prototype/shared-dialogue/tools/find_go2.py
"""
import argparse
import ipaddress
import socket
import sys

import ifaddr
from unitree_webrtc_connect.multicast_scanner import (
    FAMILY_GROUPS, MULTICAST_PORT, RECV_PORT, _QUERY_NAME, _collect)

SKIP_PREFIXES = ("lo", "utun", "awdl", "llw")  # loopback, VPN/TUN, Apple peer links


def lan_interfaces():
    found = []
    for adapter in ifaddr.get_adapters():
        if adapter.name.startswith(SKIP_PREFIXES):
            continue
        for ip in adapter.ips:
            if not isinstance(ip.ip, str):
                continue  # IPv6
            addr = ipaddress.IPv4Address(ip.ip)
            if addr.is_loopback or addr.is_link_local:
                continue  # 169.254.x.x means the cable/Wi-Fi got no address
            found.append((adapter.name, ip.ip, ip.network_prefix))
    return found


def scan(timeout):
    interfaces = lan_interfaces()
    if not interfaces:
        print("没有找到已获得 IPv4 地址的网卡：先连上 Wi-Fi 或网线。")
        return {}
    for name, ip, prefix in interfaces:
        print(f"从 {name} 发送查询（本机 {ip}/{prefix}）")

    group = FAMILY_GROUPS["Go2"][0]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    sock.bind(("", RECV_PORT))
    for _, ip, _ in interfaces:
        try:
            mreq = socket.inet_aton(group) + socket.inet_aton(ip)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        except OSError:
            pass  # Joining is only needed if replies come back as multicast.

    query = ('{"name": "%s"}' % _QUERY_NAME).encode("utf-8")
    serial_to_ip = {}
    sock.settimeout(0.2)
    for _ in range(3):  # UDP is lossy: repeat the burst.
        for name, ip, _ in interfaces:
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                sock.sendto(query, (group, MULTICAST_PORT))
            except OSError as exc:
                print(f"  {name} 发送失败：{exc}")
        _collect(sock, serial_to_ip)
    sock.settimeout(timeout)
    _collect(sock, serial_to_ip)
    sock.close()
    return serial_to_ip


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--timeout", type=float, default=3.0, help="等待回复的秒数")
    args = parser.parse_args()
    found = scan(args.timeout)
    print()
    if found:
        for serial, ip in found.items():
            print(f"找到 Go2：序列号 {serial}，IP {ip}")
        print("工作台选“同一局域网”，填上面的 IP 再连接；同一时间只能有一个控制端。")
        return 0
    print("没有 Go2 回复。可能是狗不在这个网络、还没开机完成，或这个网络屏蔽了组播；")
    print("没找到不能证明狗不在这个网络里。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
