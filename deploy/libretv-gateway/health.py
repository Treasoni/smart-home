"""Check the pinned TLS identity and require native LibreTV authentication."""
from http.client import HTTPSConnection
import json
import ssl


def main():
    context = ssl.create_default_context(cafile="/tls/server.crt")
    context.check_hostname = False
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    connection = HTTPSConnection("127.0.0.1", 18443, context=context, timeout=3)
    try:
        connection.request("GET", "/api/status")
        response = connection.getresponse()
        status = json.loads(response.read(1024 * 1024)) if response.status == 200 else {}
        return status.get("passwordRequired") is True and status.get("verified") is False
    finally:
        connection.close()


if __name__ == "__main__":
    try:
        raise SystemExit(not main())
    except (OSError, ValueError):
        raise SystemExit(1) from None
