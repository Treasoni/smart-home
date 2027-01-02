root /usr/share/nginx/html;

resolver 127.0.0.11 valid=10s ipv6=off;
set $backend api:8000;
proxy_connect_timeout 3s;
proxy_read_timeout 20s;
proxy_http_version 1.1;
proxy_set_header Host $http_host;
# Only the Web listener knows which transport accepted the request.
proxy_set_header X-Forwarded-Proto $smart_home_protocol;
proxy_set_header X-Forwarded-Host "";
proxy_set_header X-Forwarded-Port "";
proxy_set_header X-Forwarded-For "";
proxy_set_header Forwarded "";
proxy_set_header X-Smart-Home-Public $smart_home_public;
proxy_set_header X-Smart-Home-Gateway-Token "";

location ^~ /internal { return 404; }
location ~ ^/(?:api/(?:admin|cinema)|cinema|setup)(?:/|$) { return 404; }

location = /api/models {
    client_max_body_size 20m;
    proxy_request_buffering off;
    proxy_pass http://$backend;
    add_header Cache-Control "no-store" always;
}

location = /api/textures {
    client_max_body_size 8m;
    proxy_request_buffering off;
    proxy_pass http://$backend;
    add_header Cache-Control "no-store" always;
}

location = /api/device-events {
    proxy_pass http://$backend;
    proxy_buffering off;
    proxy_cache off;
    gzip off;
    proxy_read_timeout 35s;
    add_header Cache-Control "no-store" always;
}

location /api/ {
    proxy_pass http://$backend;
    add_header Cache-Control "no-store" always;
}

location = /home.webmanifest {
    types { application/manifest+json webmanifest; }
    add_header Cache-Control "no-cache" always;
    try_files $uri =404;
}

location = /home-sw.js {
    types { application/javascript js; }
    add_header Cache-Control "no-cache" always;
    add_header X-Content-Type-Options nosniff always;
    try_files $uri =404;
}

location / {
    add_header Content-Security-Policy "frame-ancestors 'none'" always;
    try_files $uri $uri/ /index.html;
}
