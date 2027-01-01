# Opt in only on the GRiGO application server. origin.inc is reviewed and
# installed on that host to preserve its proxy, headers and access controls.
# Keep API responses, OAuth callbacks, assets and release.txt out of these locations.
location = / {
    include /etc/nginx/grigo/origin.inc;
    proxy_intercept_errors on;
    error_page 502 503 504 /__grigo_unavailable.html;
}

location = /class {
    include /etc/nginx/grigo/origin.inc;
    proxy_intercept_errors on;
    error_page 502 503 504 /__grigo_unavailable.html;
}

location = /class/ {
    include /etc/nginx/grigo/origin.inc;
    proxy_intercept_errors on;
    error_page 502 503 504 /__grigo_unavailable.html;
}

location = /class/index.html {
    include /etc/nginx/grigo/origin.inc;
    proxy_intercept_errors on;
    error_page 502 503 504 /__grigo_unavailable.html;
}

location = /__grigo_unavailable.html {
    internal;
    # $request_uri still holds the original address after error_page redirects.
    # Use fixed filenames, never a path derived from caller input.
    set $grigo_offline_file studio;
    if ($request_uri ~ "^/(?:class(?:/|[?]|$)|[?](?:[^&]*&)*site(?:[=&]|$))") {
        set $grigo_offline_file runtime-web;
    }
    alias /var/www/grigo-offline/current/$grigo_offline_file.html;
    default_type text/html;
    charset utf-8;
    add_header Cache-Control no-store always;
    add_header X-Content-Type-Options nosniff always;
    add_header Referrer-Policy no-referrer always;
    add_header X-Frame-Options DENY always;
}
