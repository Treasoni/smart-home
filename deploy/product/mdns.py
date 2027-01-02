"""Advertise the installation's stable LAN name over IPv4 mDNS. No credentials."""

import os
from pathlib import Path
import re
import socket
import struct
import sys
import time

GROUP = "224.0.0.251"
PORT = 5353
TTL = 120
LAN_HOST = re.compile(r"smart-home-[0-9a-f]{8}\.local")
TYPE_A, TYPE_ANY = 1, 255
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
            if pointer >= len(packet) or pointer in seen:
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
        labels.append(packet[offset:offset + length].decode("ascii"))
        offset += length
    return ".".join(labels).rstrip(".").lower(), (end if jumped else offset)


def parse_question(packet):
    if len(packet) < 12:
        return None
    ident, flags, questions, _, _, _ = HEADER.unpack_from(packet)
    # Standard query with one question. Known-answer records are allowed.
    if flags & 0x8000 or (flags & 0x7800) or questions != 1:
        return None
    try:
        name, end = decode_name(packet, 12)
    except (ValueError, UnicodeError):
        return None
    if end + QUESTION.size > len(packet):
        return None
    qtype, qclass = QUESTION.unpack_from(packet, end)
    return ident, name, qtype, qclass, packet[12:end + QUESTION.size]


def response_for(packet, host, address):
    """Return (response bytes, unicast) for an exact A/ANY query for this installation."""
    question = parse_question(packet)
    if not question:
        return None
    ident, name, qtype, qclass, raw_question = question
    if name != host or qtype not in (TYPE_A, TYPE_ANY) or (qclass & 0x7FFF) not in (CLASS_IN, TYPE_ANY):
        return None
    try:
        packed_address = socket.inet_aton(address)
    except OSError:
        return None
    answer = b"\xc0\x0c" + ANSWER.pack(TYPE_A, CLASS_IN | FLUSH, TTL, 4) + packed_address
    header = HEADER.pack(ident, 0x8400, 1, 1, 0, 0)
    return header + raw_question + answer, bool(qclass & 0x8000)


def join_group(sock):
    """Join the mDNS group on every interface available to this host."""
    indexes = []
    if sys.platform.startswith("linux") and hasattr(socket, "if_nameindex"):
        try:
            indexes = sorted({index for index, _ in socket.if_nameindex()})
        except OSError:
            indexes = []
    joined = False
    group = socket.inet_aton(GROUP)
    for index in indexes:
        try:
            # struct ip_mreqn on Linux: group, local address, interface index.
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            group + socket.inet_aton("0.0.0.0") + struct.pack("=i", index))
            joined = True
        except OSError:
            continue
    if not joined:
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            group + socket.inet_aton("0.0.0.0"))
        except OSError:
            pass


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


def open_socket():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        sock.bind(("", PORT))
        join_group(sock)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 0)
        sock.settimeout(1.0)
        return sock
    except OSError:
        sock.close()
        raise


def serve(path=Path("/data/lan-host")):
    host = None
    sock = None
    try:
        while True:
            current = read_host(path)
            if current != host:
                host = current
                if host is None and sock is not None:
                    sock.close()
                    sock = None
            if host is None:
                time.sleep(1)
                continue
            if sock is None:
                try:
                    sock = open_socket()
                    print("局域网名称广播", host, flush=True)
                except OSError as exc:
                    print("无法监听 mDNS，将重试：", exc, file=sys.stderr, flush=True)
                    time.sleep(5)
                    continue
            try:
                packet, peer = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                sock.close()
                sock = None
                time.sleep(1)
                continue
            address = local_address_for(peer[0])
            if not address:
                continue
            result = response_for(packet, host, address)
            if not result:
                continue
            payload, unicast = result
            try:
                if unicast or peer[1] != PORT:
                    sock.sendto(payload, peer)
                else:
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                                    socket.inet_aton(address))
                    sock.sendto(payload, (GROUP, PORT))
            except OSError:
                continue
    finally:
        if sock is not None:
            sock.close()


if __name__ == "__main__":
    try:
        serve(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/data/lan-host"))
    except KeyboardInterrupt:
        pass
