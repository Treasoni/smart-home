#!/bin/sh
set -eu

config=/opt/libretv-gateway/nginx.conf
previous=$(sha256sum /tls/server.crt /tls/server.key)
(
    while sleep 5; do
        if current=$(sha256sum /tls/server.crt /tls/server.key 2>/dev/null) &&
            [ "$current" != "$previous" ] &&
            /usr/sbin/nginx -c "$config" -t -q &&
            /usr/sbin/nginx -c "$config" -s reload; then
            previous=$current
        fi
    done
) &

exec /usr/sbin/nginx -c "$config"
