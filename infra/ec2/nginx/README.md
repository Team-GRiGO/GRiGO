# EC2 offline pages (#145)

## Local check

Run from the repository root on Linux with Python 3 and nginx. Use
`--nginx /path/to/nginx` for a local binary. The check runs nginx on
loopback with a temporary configuration, the original application HTML and
a stub HTTP upstream. It requires no credentials or cloud services.

```sh
python3 infra/ec2/nginx/check.py
python3 infra/ec2/nginx/check.py --preview 18145
```

The first command checks both documents on 502, 503 and 504, unchanged JSON
from the API, upstream recovery and a refused upstream connection. The second
serves a local demo until Ctrl+C. Open [Studio](http://127.0.0.1:18145/#make)
and [a visitor site](http://127.0.0.1:18145/?site=demo) in a browser.
Expect “잠시 이용할 수 없어요” and “사이트를 잠시 열 수 없어요” respectively.
Click **다시 시도** on each. The demo returns 503 once per new URL, then a
200 confirmation on the original URL. Change the query string to try again.

## Opt in on a reviewed application server

This repository does not establish what is installed on the live host.
First review `nginx -T` privately and back up the current configuration outside
`/etc/nginx`. Do not publish the dump. The sample is for the application
server that serves Studio at `/` and visitor pages at `/?site=…` and `/class/`.
Keep it off dedicated API hosts and static publishing origins.

1. Check for conflicting locations, rewrites, ACLs, inherited headers and
   server-wide error handling. Exact locations take precedence over
   `location /`. Preserve all proxy, host, auth and access settings in a
   root-owned `/etc/nginx/grigo/origin.inc` shared by the document locations.
   Use the existing `proxy_pass http://127.0.0.1:PORT;` with the current
   active port and no URI suffix. The deploy script switches this port.
   Keep interception and error pages out of this shared file. Keep API
   interception off. Stop if the existing rules cannot be preserved.
2. For a fresh installation, run as the authorized host operator from a
   reviewed release. Use root-owned directories, readable by nginx.

   ```sh
   set -eu
   install -d -m 755 /etc/nginx/grigo /var/www/grigo-offline/blue
   test -s /etc/nginx/grigo/origin.inc
   install -m 644 infra/ec2/nginx/offline-pages.inc /etc/nginx/grigo/offline-pages.inc
   for app in studio runtime-web; do
     install -m 644 "apps/$app/offline/unavailable.html" "/var/www/grigo-offline/blue/$app.html"
   done
   ln -sT blue /var/www/grigo-offline/current
   ```

3. Add `include /etc/nginx/grigo/offline-pages.inc;` directly inside the
   reviewed `server` block. Keep the existing catch-all and API locations.
   Check `nginx -t` before reloading. Confirm successful pages, auth, and
   JSON responses. Verify outage behavior on an isolated host. A CDN can
   override errors or cache them independently, so inspect its rules too.

Only the exact document locations use
[proxy_intercept_errors](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_intercept_errors).
The internal [error_page](https://nginx.org/en/docs/http/ngx_http_core_module.html#error_page)
keeps the 502, 503 or 504 status and sends `Cache-Control: no-store`. This is
important for `/sites/{siteId}`, whose 503 may carry application JSON.

## Release and rollback

`deploy.sh` opts in only when the exact include path is active in `nginx -T`.
It stages both HTML files in the inactive blue or green directory. The
`current` symlink changes atomically only after the public release check
passes. Configuration changes still require separate operator review.

To revert the documents before the next deployment, confirm the previous
slot still contains both approved files, then switch back under the same
deployment lock. For example, if the previous slot was blue, run

```sh
(
  set -eu
  exec 9>/run/grigo-deploy.lock
  flock -n 9
  cd /var/www/grigo-offline
  test -s blue/studio.html && test -s blue/runtime-web.html || exit 1
  ln -sfnT blue next
  mv -Tf next current
)
```

To disable the hook, restore the previous server configuration including
its original proxy settings and run `nginx -t && nginx -s reload`. Check
that the previously active application port is still correct before reload.
