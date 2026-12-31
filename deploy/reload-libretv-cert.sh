#!/bin/sh
set -eu

# The hub can replace the shared certificate after the gateway starts.
old=$(sha256sum /tls/server.crt /tls/server.key)
(
    while sleep 5; do
        if current=$(sha256sum /tls/server.crt /tls/server.key 2>/dev/null) &&
            [ "$current" != "$old" ] &&
            nginx -t -q && nginx -s reload; then
            old=$current
        fi
    done
) &
