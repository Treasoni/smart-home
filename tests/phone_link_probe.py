"""Private network probe. Run inside the client container via phone_link_smoke.py."""

import base64
import hashlib
import http.client
import ipaddress
import json
import secrets
import socket
import ssl
import struct
import sys
import time

from cryptography import x509
from cryptography.hazmat.primitives import serialization

sys.path.insert(0, "/opt/product")
import mdns

values = json.load(sys.stdin)
link = values["link"]
_, _, _, _, host, key = link.split("/")
address = values["address"]
instance = host.split(".")[0] + "._homehub._tcp.local"
service = "_homehub._tcp.local"
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.bind(("", 5353))
interface = socket.inet_aton(mdns.local_address_for(address))
sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton("224.0.0.251") + interface)
sock.settimeout(0.6)
q = struct.pack("!6H", 0, 0, 1, 0, 0, 0) + b"\x08_homehub\x04_tcp\x05local\x00" + struct.pack("!HH", 12, 1)
until = time.monotonic() + 13
while time.monotonic() < until:
    mdns.broadcast(sock, socket.inet_ntoa(interface), q)
    try:
        packet, peer = sock.recvfrom(4096)
    except socket.timeout:
        continue
    if peer[0] != address or b"smarthome-lan" in packet or key.encode() in packet:
        continue
    _, flags, qd, an, ns, ar = struct.unpack_from("!6H", packet)
    if not flags & 0x8000 or qd or ns:
        continue
    seen = {}
    off = 12
    for _ in range(an + ar):
        name, off = mdns.decode_name(packet, off)
        kind, cls, ttl, n = struct.unpack_from("!HHIH", packet, off)
        off += 10
        seen[name, kind] = packet[off : off + n]
        off += n
    if (service, 12) not in seen:
        continue
    assert mdns.decode_name(seen[service, 12], 0)[0] == instance
    srv = seen[instance, 33]
    assert struct.unpack_from("!HHH", srv) == (0, 0, 8443)
    assert mdns.decode_name(srv, 6)[0] == host
    assert seen[instance, 16] == b"\x03v=1"
    assert ipaddress.IPv4Address(seen[host, 1]) == ipaddress.IPv4Address(address)
    break
else:
    raise RuntimeError("no matching DNS-SD response")
sock.close()

ctx = ssl.create_default_context(cadata=ssl.DER_cert_to_PEM_cert(base64.b64decode(values["leaf"])))
ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN


def request(method, path, data=None, denied=False):
    authority = host + ":8443"
    conn = http.client.HTTPSConnection(host, 8443, context=ctx, timeout=5)
    stream = ctx.wrap_socket(socket.create_connection((address, 8443), 5), server_hostname=host)
    cert = x509.load_der_x509_certificate(stream.getpeercert(binary_form=True))
    spki = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    assert hashlib.sha256(spki).hexdigest() == key
    conn.sock = stream
    headers = {
        "Origin": "https://" + authority,
        "Host": authority,
        "X-Smart-Home": "1",
        "Content-Type": "application/json",
    }
    if values.get("cookie"):
        headers["Cookie"] = values["cookie"]
    conn.request(method, path, json.dumps(data) if data else None, headers)
    reply = conn.getresponse()
    body = reply.read()
    if denied:
        assert reply.status in (400, 403, 422) and not reply.getheader("Set-Cookie"), (path, reply.status)
        conn.close()
        return
    assert reply.status in (200, 201), (path, reply.status)
    if reply.getheader("Set-Cookie"):
        values["cookie"] = reply.getheader("Set-Cookie").split(";")[0]
    conn.close()
    return json.loads(body)


if not values.get("cookie"):
    status = request("GET", "/api/auth/session")
    assert status["claim"]["issued"] and status["setup_required"]
    request("POST", "/api/auth/setup", {"username": "GuestLab", "password": secrets.token_hex(16)}, denied=True)
    request(
        "POST",
        "/api/auth/setup",
        {"username": "OfflineLab", "password": secrets.token_hex(16), "claim_code": values["claim"]},
    )
    assert values.get("cookie")
    assert request("GET", "/api/connect")["phone"]["link"] == link
else:
    try:
        ctx.wrap_socket(socket.create_connection((values["stale"], 8443), 5), server_hostname=host).close()
    except ssl.SSLCertVerificationError:
        pass
    else:
        raise AssertionError("stale IP should not be trusted")
    assert request("GET", "/api/auth/session")["user"]["username"] == "OfflineLab"
    assert request("GET", "/api/connect")["phone"]["link"] == link
print(json.dumps({"cookie": values["cookie"]}))
