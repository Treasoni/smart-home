"""Advertise the installation's stable LAN name over IPv4 mDNS. No credentials."""

import argparse
import errno
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import re
import socket
import struct
import sys
import time

GROUP = "224.0.0.251"
PORT = 5353
TTL = 30
SERVICE = "_homehub._tcp.local"
PRIVATE = tuple(IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
LAN_HOST = re.compile(r"smart-home-[0-9a-f]{8}\.local")
TYPE_A, TYPE_PTR, TYPE_TXT, TYPE_SRV, TYPE_ANY = 1, 12, 16, 33, 255
CLASS_IN = 1
FLUSH = 0x8000
HEADER = struct.Struct("!6H")
QUESTION = struct.Struct("!HH")
ANSWER = struct.Struct("!HHIH")


def read_host(path):
    try:
        host = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    return host if LAN_HOST.fullmatch(host) else None


def decode_name(packet, offset):
    labels = []
    seen = set()
    jumped = False
    end = offset
    while True:
        if offset >= len(packet):
            raise ValueError("truncated name")
        length = packet[offset]
        if length == 0:
            offset += 1
            break
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(packet):
                raise ValueError("truncated pointer")
            pointer = ((length & 0x3F) << 8) | packet[offset + 1]
            if pointer < 12 or pointer >= offset or pointer in seen or len(seen) >= 16:
                raise ValueError("invalid pointer")
            seen.add(pointer)
            if not jumped:
                end = offset + 2
            offset = pointer
            jumped = True
            continue
        if length & 0xC0 or offset + 1 + length > len(packet):
            raise ValueError("invalid label")
        offset += 1
        label = packet[offset:offset + length].decode("ascii")
        if "." in label or len(labels) >= 20:
            raise ValueError("invalid name")
        labels.append(label)
        offset += length
    return ".".join(labels).rstrip(".").lower(), (end if jumped else offset)


def private(address):
    try:
        ip = IPv4Address(address)
    except ValueError:
        return False
    return any(ip in network for network in PRIVATE)


def wire(name):
    return b"".join(bytes([len(label)]) + label.encode("ascii") for label in name.split(".")) + b"\0"


def records(host, address):
    # PTR is shared. Flush stale SRV/TXT and A records on a DHCP change.
    instance = host.split(".")[0] + "." + SERVICE
    return {
        (SERVICE, TYPE_PTR): wire(instance),
        (instance, TYPE_SRV): struct.pack("!HHH", 0, 0, 8443) + wire(host),
        (instance, TYPE_TXT): b"\x03v=1",
        (host, TYPE_A): socket.inet_aton(address),
    }


def response(host, address, answers, ident=0, legacy_questions=b"", count=0):
    rows = records(host, address)
    extra = [key for key in rows if key not in answers and key[1] != TYPE_PTR] if any(
        t in (TYPE_SRV, TYPE_PTR) for _, t in answers) else []
    packet = HEADER.pack(ident, 0x8400, count, len(answers), 0, len(extra)) + legacy_questions
    for name, kind in [*answers, *extra]:
        value = rows[name, kind]
        flags = CLASS_IN if count or kind == TYPE_PTR else CLASS_IN | FLUSH
        packet += wire(name) + ANSWER.pack(kind, flags, 10 if count else TTL, len(value)) + value
    return packet


def response_for(packet, host, address, legacy=False):
    """Answer only our LAN name and DNS-SD service. Never publish a trust anchor."""
    if len(packet) < HEADER.size or not LAN_HOST.fullmatch(host) or not private(address):
        return None
    ident, flags, count, _, _, _ = HEADER.unpack_from(packet)
    if flags & 0xF800 or not 1 <= count <= 24:
        return None
    rows = records(host, address)
    answers = []
    unicast = True
    offset = HEADER.size
    try:
        for _ in range(count):
            name, offset = decode_name(packet, offset)
            qtype, qclass = QUESTION.unpack_from(packet, offset)
            offset += QUESTION.size
            if (qclass & 0x7FFF) not in (CLASS_IN, TYPE_ANY):
                continue
            for key in rows:
                if name == key[0] and qtype in (key[1], TYPE_ANY):
                    if key not in answers:
                        answers.append(key)
                    unicast &= bool(qclass & FLUSH)
    except (ValueError, struct.error):
        return None
    if not answers:
        return None
    if legacy:
        return response(host, address, answers, ident, packet[12:offset], count), True
    return response(host, address, answers), unicast


def linux_addresses(selected=None):
    import fcntl
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        for index, name in socket.if_nameindex():
            if selected and name != selected:
                continue
            if not selected and name.startswith(("docker", "veth", "br-", "tun", "tailscale", "wg")):
                continue
            try:
                data = fcntl.ioctl(probe, 0x8915, struct.pack("256s", name.encode()))  # SIOCGIFADDR
            except OSError:
                continue
            ip = socket.inet_ntoa(data[20:24])
            if private(ip):
                found[ip] = index
    return found


def interfaces(selected=None):
    """Refresh actual host addresses, including networks with no WAN/default route."""
    if sys.platform.startswith("linux"):
        return set(linux_addresses(selected))
    ip = local_address_for("224.0.0.251")
    return {ip} if private(ip) else set()


def local_address_for(peer):
    """The local IPv4 address the kernel routes to this peer. connect() sends no packet."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect((peer, 9))
        return probe.getsockname()[0]
    except OSError:
        return None
    finally:
        probe.close()


def open_socket(addresses):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        sock.bind(("", PORT))
        for address in addresses:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            socket.inet_aton(GROUP) + socket.inet_aton(address))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 0)
        sock.settimeout(1.0)
        return sock
    except OSError:
        sock.close()
        raise


def broadcast(sock, address, payload, interface=None):
    packed = socket.inet_aton(address)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, packed)
    except OSError as exc:
        if exc.errno != errno.ENOPROTOOPT or not sys.platform.startswith("linux"):
            raise
        # Some Linux user-mode emulators omit IP_MULTICAST_IF. Preserve
        # interface isolation via a per-datagram in_pktinfo, never the WAN.
        index = linux_addresses(interface).get(address)
        if index is None:
            raise
        info = struct.pack("=I4s4s", index, packed, bytes(4))
        sock.sendmsg([payload], [(socket.IPPROTO_IP, getattr(socket, "IP_PKTINFO", 8), info)], 0, (GROUP, PORT))
    else:
        sock.sendto(payload, (GROUP, PORT))


def serve(path=Path("/data/lan-host"), fixed_host=None, interface=None):
    host, sock, addresses = None, None, set()
    check_at, repeat_at = 0, None
    try:
        while True:
            now = time.monotonic()
            if now >= check_at:
                check_at = now + 2
                current, found = fixed_host or read_host(path), interfaces(interface)
                if (host, addresses) != (current, found):
                    host, addresses = current, found
                    if sock:
                        sock.close()
                        sock = None
            if not host or not addresses:
                time.sleep(1)
                continue
            new = sock is None
            if new:
                try:
                    sock = open_socket(addresses)
                    print("家庭局域网发现", host, SERVICE, flush=True)
                except OSError as exc:
                    print("无法监听 mDNS，将重试", exc, file=sys.stderr, flush=True)
                    time.sleep(3)
                    continue
            if new or (repeat_at and now >= repeat_at):
                for address in addresses:
                    try:
                        broadcast(sock, address, response(host, address, [(SERVICE, TYPE_PTR)]), interface)
                    except OSError:
                        pass
                repeat_at = now + 1 if new else None
            try:
                packet, peer = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                sock.close()
                sock = None
                time.sleep(1)
                continue
            if not private(peer[0]) or peer[0] in addresses:
                continue
            address = local_address_for(peer[0])
            if address not in addresses:
                continue
            result = response_for(packet, host, address, legacy=peer[1] != PORT)
            if result:
                payload, unicast = result
                try:
                    if unicast:
                        sock.sendto(payload, peer)
                    else:
                        broadcast(sock, address, payload, interface)
                except OSError:
                    continue
    finally:
        if sock:
            sock.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="在家庭局域网发布 Home 中枢的名称和服务")
    parser.add_argument("path", type=Path, nargs="?", default=Path("/data/lan-host"))
    parser.add_argument("--host", help="使用本机中枢的专属名称，无须挂载中枢数据卷")
    parser.add_argument("--interface", help="只在指定的 Linux 家庭网卡响应")
    args = parser.parse_args()
    if args.host is not None and not LAN_HOST.fullmatch(args.host):
        parser.error("中枢名称格式不正确")
    if args.interface and not sys.platform.startswith("linux"):
        parser.error("此系统不支持指定网卡")
    try:
        serve(args.path, args.host, args.interface)
    except KeyboardInterrupt:
        pass
