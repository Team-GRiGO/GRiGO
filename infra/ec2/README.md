# EC2 isolated backend trial

## 2026-12-28: active internal test service

The trial server uses `grigo-backend-test.service`, bound to `127.0.0.1:8002`.
It starts on boot and has been restarted and health-checked; a full EC2 reboot
has not been tested. The example service file uses placeholders and is not the
exact installed unit. It requires a separately configured environment file.
Never put a secret value in that file: use the Secrets Manager ARN. This is a
mock-auth, SQLite test service, not a public or production deployment. The
currently deployed PR code has no verified generation quota; each generation
may call the paid OpenAI API more than once due to output-repair retries.

An authorized teammate can use Session Manager to run a test from this host:

```sh
curl -fsS http://127.0.0.1:8002/health
curl -sS -X POST http://127.0.0.1:8002/v1/sites/founder-a/generations \
  -H 'Authorization: Bearer dev-a' \
  -H 'Idempotency-Key: replace-with-a-new-unique-test-id' \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"동네 꽃집 소개 페이지를 만들어줘"}'
```

Use the returned jobId in the GET URL `/v1/sites/founder-a/generations/JOB_ID`
with the same Authorization header. The `dev-a` token is a public mock value,
not a real credential. SSM users with sufficient OS access can retrieve the
server's OpenAI key, so grant access only to trusted testers.

This is a temporary, local-only mock-auth test, not a public deployment. The
EC2 security group should have no inbound rules. The server must reach SSM,
PyPI and `api.openai.com` through outbound HTTPS. The EC2 role does not need
OpenAI credentials or permission to read S3 when using a presigned URL.

`make_test_bundle.py` creates an explicitly allowlisted ZIP without `.env`,
credentials, local SQLite data, Git metadata, or team KB. It includes uncommitted
working-tree code; review and compare the displayed SHA-256 before using it.
The generated file is ignored by Git. Do not upload it to a public bucket or an
existing CloudFront origin bucket. A presigned URL is a bearer credential:
keep it private and short-lived.

After the ZIP reaches the EC2 instance and its hash is verified, extract into a
fresh private directory, install Python 3.12 and uv, then run `uv sync --frozen
--no-dev`. Set a limited OpenAI trial project key in the current shell using a
hidden prompt and launch `bash infra/ec2/run_local_test.sh`. It listens only on
127.0.0.1:8000, uses mock authentication and a local SQLite daily job limit of 5.
The limit is per site and UTC day, not an OpenAI account spending cap; retries
may call the model twice. It is not safe to expose to the internet.

Linux users sharing the same Session Manager OS account, and users with sudo,
can access environment variables and server files. A `.env` file, shell
permissions, or Secrets Manager cannot hide a usable secret from them. Root EBS
encryption is also disabled on the currently reported instance. Use a separate
restricted test key, do not store customer data, and revoke or rotate the key
when the test ends. Session output/logging settings can also affect secrecy.

The team user's existing SSM permissions do not grant EC2 start/stop. An owner
must stop the instance after testing to reduce compute charges; EBS charges
continue. Stop is distinct from terminate, which currently deletes the root disk.

## Attached files

`POST /v1/sites/{siteId}/files` takes images up to 5 MB. nginx refuses bodies over 1 MB
unless its `server` block sets `client_max_body_size 6m;`. The files are kept under
`$GRIGO_DATA/files`, so back up that folder together with the SQLite file.

## Founder workspaces on SQLite

A signed-in founder without an A/B assignment gets one private workspace on the
first generation (`POST /v1/auth/site`). It has no public page until the first
release, and the address stays the same after that. Existing A/B assignments take
priority. Each provider account has its own user ID, so Google and Kakao logins of
one person are two workspaces.

For now only the team can use Studio on this server. Add each person's internal userId
to `GRIGO_TEAM_USER_IDS` in `/etc/grigo/alpha.env` (comma-separated), then restart. Google and Kakao logins of one
person have different IDs. To find yours, sign in and open `/v1/auth/me`. The A/B founders
are always allowed. Add the IDs before rollout: without them, everyone else gets a 403 and
their saved work stays hidden, not deleted. Removing an ID works from the next restart,
without a new login. Public pages, visitor logins, the operations API and the
support chat (fixed answers, no AI) are not affected.

Keep team approval enabled. Setting limits does not change the approved users.
Before any future rollout to all founder OAuth users, agree on two non-negative
daily request caps. Set `GRIGO_DAILY_JOB_LIMIT` per account across all owned sites
and `GRIGO_DAILY_TOTAL_JOB_LIMIT` across the shared database. Zero blocks new
requests. In unrestricted OAuth mode, live AI startup fails without both limits.
The existing team-only setup has no implicit request caps.

Each account has separate counters for page jobs, preliminary questions and form
proposals. All three draw on the same service allowance, resetting at midnight KST.
Live providers may bill multiple attempts for one request. Monitor the usage API
and provider charges separately. Requests accepted before any limit was enabled
have no stored counters. For first activation, retain team approval until a full
KST day starts with counters enabled on every process sharing this database.

The SQLite records store the account assignment.
Back up the database before rollout. Reverting the app hides personal workspaces
and may hide their public URLs. Retain the database and restore the compatible
Studio, control API and runtime together to bring them back. Existing landing
pages without `siteName` still load. To rename a site, use the pencil next
to its name in Studio, save and publish again. The site ID stays fixed.

## Visitor login (customers)

founder-b keeps its visitor login. Other sites stay closed with real login until both
`GRIGO_CUSTOMERS=1` and `GRIGO_FORWARDED_HOPS` are set. Decide how long member records are
kept and how they are deleted (#195) first. All sites use the same registered callback.

## Bookings

Booking stays closed with real login until both `GRIGO_BOOKING=1` and `GRIGO_FORWARDED_HOPS`
are set and visitor login is open on the site. It stores names and phone numbers, so decide
the privacy notice, the retention period and deletion (#195) first.

## Orders

Ordering stays closed with real login until both `GRIGO_ORDERS=1` and `GRIGO_FORWARDED_HOPS`
are set and visitor login is open on the site. It stores names and phone numbers, so #195 comes
first here too. Keep it off until payment (#187) exists: every order expires after 30 minutes.

## Visitor applications (forms)

Forms stay closed with real login until both `GRIGO_FORMS=1` and `GRIGO_FORWARDED_HOPS`
are set. Decide the privacy notice, the retention period and the isolated server first.

`GRIGO_FORWARDED_HOPS` is the position of the visitor in `X-Forwarded-For`, counted from
the right. Check it on the server: with a wrong value many visitors share one limit of
five applications in ten minutes. The value has not been verified on the EC2 host.
Anything other than 1 to 9 keeps forms closed. Restarting the runtime resets this
limit; the limit of 300 a day per site stays.

Answers are in the `submissions` table of the same SQLite file. Reverting the app keeps
the table, but pages that carry a `form` do not load in the older version.

## Login conversion records

With real login nothing is recorded until both `GRIGO_CONVERSIONS=1` and `GRIGO_FORWARDED_HOPS`
are set. At most 20 login starts per address in ten minutes and 2,000 a day (Korean time) are
recorded. Logins over a limit still work but are missing from the numbers. The log says
`daily login start limit reached` when the daily limit is reached.

## Actual AWS cost (operator screen)

Off until `GRIGO_AWS_COSTS=1`. The server then reads Cost Explorer once a day at 09:00 Korean
time (00:00 UTC), and about hourly after a failure. AWS charges for every request and page.

1. Tag the resources: `Project=GRiGO` for GRiGO only, `Project=Shared` for shared ones. Upper and
   lower case matter. Any other value is treated as another project and left out.
2. In Billing, open Cost allocation tags and activate `Project`. The tag can take up to 24 hours to
   appear there and another 24 hours to take effect. Earlier days stay untagged unless the
   billing administrator requests a backfill, and a backfill cannot add tags a resource did not have then.
3. As an AWS admin, run `infra/ec2/aws-costs.sh <instance id>`. It adds only
   `ce:GetCostAndUsage` to the instance role. This is not limited to one project: the
   server can read the cost of the whole account. The app does not store or return the
   cost of other projects. Cost Explorer must be enabled in the account.
4. Set `GRIGO_AWS_COSTS=1` in `/etc/grigo/alpha.env` on the production server only and restart.
   If the log says `AWS costs not collected: AccessDeniedException`, check step 3.

Amounts are `UnblendedCost` in USD per UTC day. Credits and refunds are part of it, so totals can
look lower than the usage, or negative. Recent days are estimates and are replaced on the next run.

To switch off, remove the setting and restart. Collected days stay on the screen. To remove the
permission too, run `aws iam delete-role-policy --role-name <role> --policy-name read-costs`.
An older release ignores the stored `aws-cost` and `aws-cost-status` records.

## Landing view and API request counts

Off by default. To turn on, an AWS admin runs `aws-traffic.sh <instance id>` once, then add
`GRIGO_TRAFFIC_METRICS=1` to `/etc/grigo/alpha.env` and deploy. Every process that starts with the setting
counts in memory and sends once a minute to the CloudWatch namespace `GRiGO/Traffic`. Staging never counts.
To switch off, remove the setting and deploy. Stored counts stay until CloudWatch expires them (five-minute
sums after 63 days, hourly sums after 455). Time switched off shows as missing data after turning it on again.

Cost drivers: six custom metrics, about 43,000 `PutMetricData` calls a month, and six metrics per
`GetMetricData` query, at most one query per period every two minutes while an operator looks. Expect a few
US dollars a month and check the current CloudWatch prices for the region.

Limits:

- Bots that load the landing page count as views.
- A killed process loses up to about a minute. A normal stop sends the rest.
- If sending is refused or cannot connect, up to 24 hours of counts wait in memory and keep their original time.
- If a call times out, CloudWatch may or may not have the counts. They are not sent again, because that could
  count them twice. The lost minutes show as missing.
- During a deploy both processes send and CloudWatch adds them up. Minutes lost by one of them then do not
  show as missing.
- `deploy.sh` asks the port directly, so its checks are not counted. For the page checker, add a random
  `GRIGO_INTERNAL_TOKEN` to `alpha.env`, which the web and the checker both load, and restart both. Without it,
  its requests count as public API requests.
  Other visitors are counted even if they send the `X-GRIGO-Internal` header.

## Page checker (#181)

`grigo-check@PORT.service` runs `python -m workers.checks.main --loop` next to the web
release on the same port. It is off until `/etc/grigo/enable-checks` exists. It has not
run on the EC2 host yet.

Prepare first:

- Node, AWS CLI v2 and a browser with its OS libraries, usable by `ssm-user`. A service does
  not read the login profile of `ssm-user`, so a Node installed there needs a `PATH` line below.
- In `alpha.env`, the same `GRIGO_PUBLISH_STACK` and `GRIGO_PUBLISH_ACCOUNT` as the control API.
- EC2 role: `cloudformation:DescribeStacks`, `route53:GetHostedZone` and
  `cloudfront-keyvaluestore:GetKey`. The checker also calls `sts:GetCallerIdentity`. Its
  automatic recovery only reads at AWS, so it needs no write permission.

Choose one browser. Neither has been tested on the host. For an installed Chrome set
`BROWSER_CHANNEL=chrome`. Otherwise use the Chromium of the release's own Playwright version, in
the home of `ssm-user` or in `PLAYWRIGHT_BROWSERS_PATH`. Install that Chromium again whenever the
Playwright version changes, before the deploy.

Write the settings to a draft, one `NAME=value` per line without `$PATH` expansion. An empty
draft is valid. Then test them as root with the limits of the service. `alpha.env` is not loaded.

```sh
set -eu
touch /etc/grigo/enable-checks.draft  # then add PATH, BROWSER_CHANNEL, PLAYWRIGHT_BROWSERS_PATH if needed
root="/opt/grigo/${PORT:?set the live port}"
probe() {
  systemd-run --wait --pipe --collect --uid=ssm-user -p "WorkingDirectory=$root" \
    -p EnvironmentFile=/etc/grigo/enable-checks.draft -p UMask=0077 -p NoNewPrivileges=yes \
    -p CPUWeight=50 -p MemoryMax=1G -p OOMPolicy=continue -p OOMScoreAdjust=500 \
    /usr/bin/env "$@"
}
probe node infra/ec2/check-browser.mjs  # BROWSER_OK
probe aws --version                     # aws-cli/2
```

Turn it on. The next deploy then starts the checker, or start it now for the live port:

```sh
mv /etc/grigo/enable-checks.draft /etc/grigo/enable-checks
install -m 644 "$root/infra/ec2/grigo-check@.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now "grigo-check@$PORT"
```

After the RDS cutover, first install the drop-in from [the cutover guide](../postgres/web.md).
Check `systemctl status "grigo-check@$PORT"`, `journalctl -u "grigo-check@$PORT"` and the time
of the last check on the operator screen.

A deploy moves the checker once the new release is public. A checker that does not start never
fails the deploy, which prints `Page checker is not running`. Stopping the web service also stops
its checker, and starting the web again does not bring it back: run `systemctl start
"grigo-check@$PORT"`. `systemctl restart` of the web restarts both.

Turn it off:

```sh
rm -f /etc/grigo/enable-checks
systemctl disable --now grigo-check@8010 grigo-check@8011
```

The limits are initial values. Confirm them with `systemctl show -p MemoryPeak
"grigo-check@$PORT"` (if the host's systemd has it) or `systemd-cgtop` while a page is checked.

- `MemoryMax=1G`: the checker opens one browser at a time. A leak must not take the web's memory.
  `MemoryHigh` is left out on purpose: it stalls the browser, and a stalled page can be recorded as broken.
- `CPUWeight=50`: half the default share, so the web wins when the CPU is busy.
- `OOMPolicy=continue`, `OOMScoreAdjust=500`: the kernel kills the largest process, normally the browser. The checker then
  records a checker error, not a broken page. If Python is killed instead, systemd starts it again.

## Offline pages on the application host

See [nginx offline pages](nginx/README.md) for the local retry demo, optional
server setup, deployment hook and rollback. Existing hosts keep their current
nginx behavior until the operator explicitly installs the include.

## Optional Naver login on grigo.site (#201)

Production releases default to Google and Kakao. Staging stays unchanged.
Before enabling Naver for **both** Studio and visitors, confirm the rollout
decision, Naver review status, consent fields and both registered callbacks
(`https://grigo.site/v1/auth/naver/callback` and `https://grigo.site/auth/naver/callback`).

1. Preserve existing fields in the Secrets Manager JSON referenced by
   `GRIGO_OAUTH_SECRET_ARN`. Add `NAVER_CLIENT_ID` and `NAVER_CLIENT_SECRET`
   there only. Never pass credentials to the frontend build.
2. On the production host, run `sudo touch /etc/grigo/enable-naver` and
   deploy normally. The build records the public switch in the release's
   `.naver-enabled` file. Restarting an older release keeps its original setting.
   Missing credentials or incorrect start redirects block the traffic switch.
3. Verify that both `/privacy` and `/terms` list the enabled providers.
   During team-only access, each founder's Naver login has a separate user ID.
   Follow the existing team approval procedure for approved testers only
   (`GRIGO_TEAM_USER_IDS` and restart). A valid login alone does not grant
   Studio access. Do not merge identities or remove the team restriction.
4. Check sign-in, cancellation and independent logout for both roles with
   an eligible account. Test Google and Kakao too. Redirect checks alone
   cannot verify a provider's token exchange.

To disable, remove `/etc/grigo/enable-naver` and redeploy, or switch back to
a known disabled release for immediate recovery. Keep the secret fields as
long as any active or rollback release needs them. No schema change is required.
