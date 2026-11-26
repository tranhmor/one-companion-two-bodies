"""Select LAN ICE candidates without changing Windows networking settings."""
import ipaddress
import socket

AP_IP = "192.168.12.1"
WIRED_IP = "192.168.123.161"


def connection_profile(network, ip=""):
    if network not in {"ap", "sta", "wired"}:
        raise ValueError("请选择 AP 热点、Wi-Fi 局域网或网线连接")
    if network == "ap":
        return network, AP_IP  # Never send AP signaling to a leftover wired IP.
    ip = (ip or (WIRED_IP if network == "wired" else "")).strip()
    try:
        address = ipaddress.IPv4Address(ip)
        if address.is_unspecified or address.is_multicast:
            raise ValueError()
    except (ipaddress.AddressValueError, ValueError):
        raise ValueError("请填写该网络中机器狗的有效 IPv4 地址") from None
    return network, str(address)


def routed_local_ipv4(peer):
    target = ipaddress.IPv4Address(peer)
    # TUN software can redirect even a LAN socket to its default interface.
    # Prefer the directly attached subnet advertised by an actual local adapter.
    import ifaddr
    matches = []
    for adapter in ifaddr.get_adapters():
        for address in adapter.ips:
            if not isinstance(address.ip, str):
                continue
            network = ipaddress.IPv4Network((address.ip, address.network_prefix), strict=False)
            if target in network and not network.is_loopback and address.ip != peer:
                matches.append((address.network_prefix, address.ip))
    if matches:
        prefix = max(item[0] for item in matches)
        addresses = {address for bits, address in matches if bits == prefix}
        if len(addresses) != 1:
            raise ValueError("多个本机网卡处于机器狗网段，请确认直连网卡配置")
        return addresses.pop()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        # UDP connect selects a route but sends no packet.
        sock.connect((peer, 9991))
        return sock.getsockname()[0]


def pin_sdp_to_ipv4(sdp, address):
    """Keep host candidates for one interface, retaining ICE/DTLS credentials.

    Change only candidate and fallback transport addresses/ports. No certificate,
    fingerprint, password, username fragment, codec, or media direction changes.
    """
    ipaddress.IPv4Address(address)
    lines = sdp.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("m=")]
    if not starts:
        raise ValueError("SDP has no media sections")
    result = lines[:starts[0]]
    for begin, end in zip(starts, starts[1:] + [len(lines)]):
        section = lines[begin:end]
        if section[0].split()[1] == "0":
            result.extend(section)
            continue  # Keep rejected media rejected.
        candidates = [line for line in section if line.startswith("a=candidate:")]
        kept = [line for line in candidates if len(line.split()) >= 8
                and line.split()[4] == address and line.split()[6:8] == ["typ", "host"]]
        if not kept:
            raise ValueError("Selected interface has no host ICE candidate")
        fallback_port = kept[0].split()[5]
        for line in section:
            if line.startswith("a=candidate:") and line not in kept:
                continue
            if line.startswith("m="):
                tokens = line.split()
                tokens[1] = fallback_port
                line = " ".join(tokens)
            elif line.startswith("c=IN IP"):
                line = "c=IN IP4 " + address
            result.append(line)
    return "\r\n".join(result) + "\r\n"
