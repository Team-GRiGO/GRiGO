# Isolated public releases

This stack serves an exported visitor app and site snapshots. It creates a separate
CloudFront distribution, public certificate, private versioned S3 bucket and
CloudFront KeyValueStore. The visitor app reads a snapshot at /__published.json,
including extra pages. This static preview does not forward sessions or send
analytics events. Studio and its control API run separately.

## Deploy from the repository root

Use a current AWS CLI v2 with the same profile as the Python service.
Check the AWS account against the intended test account and inspect the public
grigo.site hosted zone, exact aliases, wildcard DNS and CloudFront aliases.
Stop if another service owns the wildcard. Pass an issued us-east-1 wildcard
certificate ARN via ExistingCertificate when available. Otherwise the stack
requests a certificate with DNS validation in the specified zone.

```powershell
$env:AWS_PROFILE = 'grigo-admin'
$env:GRIGO_PUBLISH_ACCOUNT = $env:TF_VAR_account_id
$env:GRIGO_PUBLISH_STACK = 'grigo-publish-108'
$identity = aws sts get-caller-identity --query Account --output text
if (!$env:GRIGO_PUBLISH_ACCOUNT -or $LASTEXITCODE -ne 0 -or $identity -ne $env:GRIGO_PUBLISH_ACCOUNT) { throw "Check account" }
$zones = aws route53 list-hosted-zones-by-name --dns-name grigo.site --output json | ConvertFrom-Json
$zone = @($zones.HostedZones | Where-Object { $_.Name -eq 'grigo.site.' -and !$_.Config.PrivateZone })
if ($LASTEXITCODE -ne 0 -or $zone.Count -ne 1) { throw "Check public zone" }
aws cloudformation deploy --region us-east-1 --stack-name $env:GRIGO_PUBLISH_STACK --template-file infra/publish/preview.yaml --parameter-overrides "ZoneId=$($zone[0].Id.Split('/')[-1])"
if ($LASTEXITCODE -ne 0) { throw "Check stack events" }
```

Build from this branch with installed npm workspaces. For section pages, install
the approved component bundle before this step. Build Studio separately
with `NEXT_PUBLIC_DOMAIN_PUBLISH=1`, `NEXT_PUBLIC_STATIC_PUBLISH=1`,
`NEXT_PUBLIC_FOUNDER_AUTH_MODE=oauth` and the control API origin. Enable
this only for a control API configured with the stack and visitor build
below. Leaving the domain flag unset keeps the existing EC2 publication flow.
Supply the publication environment to the control API process only.

```powershell
$env:NEXT_PUBLIC_STATIC_PUBLISH = '1'
$env:NEXT_PUBLIC_OFFLINE = '0'
$env:GRIGO_RUNTIME_ASSET_PREFIX = ''
npm run build -w @grigo/runtime-web
if ($LASTEXITCODE -ne 0) { throw "Runtime build failed" }
$env:GRIGO_PUBLISH_DIR = (Resolve-Path apps/runtime-web/out).Path
```

The service uses STS identity, stack outputs, hosted zone inspection, record
listing and CREATE, S3 PutObject/GetObject on artifacts and s3:ListBucket on the publish bucket (HEAD needs 404 for missing keys), and CloudFront KeyValueStore
DescribeKeyValueStore/GetKey/UpdateKeys. It checks account, zone and stack
before cloud writes. For local asset checks with no stack, set
GRIGO_PUBLISH_LOCAL=1 and GRIGO_PUBLISH_DIR to the test build.

## Publishing uploaded photos

Roll out the router in `preview.yaml` first. Check that the completed stack
exports `PhotoLayout=site-set-v1`, wait for edge propagation and restart the
control service to refresh its cached stack outputs. The publisher stops
before switching an uploaded photo to a router without that capability.
Retain this compatible router when rolling back the API or a release.

Visitor URLs stay at `/sections/photos/upload_<id>.webp`. Old pointers with
no `photos` field still resolve through their original build. New pointers
select a site and an immutable photo set in the same batch as the snapshot.
Only uploads used on the current main or additional pages enter the set.
Changing that selection writes a new set so removed names cannot reach old
objects. The common HTML, JavaScript, CSS, fonts and stock photos keep their
build keys and are checksum-checked without uploading matching objects again.
An empty selection blocks upload URLs, and closing the site blocks every path.
Old objects remain in the private bucket for recovery.

## Interrupted switch and alias maintenance

After five minutes, status polling, visibility requests and, for an approved
incident restore, the page checker (`workers.checks.main`) release abandoned
reservations when the batch was never journalled or every original key still
matches. Changed or unreadable pointers retain the recovery journal.

Route EDGE_RECOVERY_REQUIRED error logs to the on-call operator. The target
state indicates an acknowledged edge change without a committed DB release.
An unexpected pointer or changed ownership on the same operation also alerts.
Automatic checks ignore a stale read when another worker already cleared or
replaced that operation.

Stop all publishers and drain queued writes. On the EC2 host move `/etc/grigo/enable-checks`
aside and run `systemctl disable --now grigo-check@8010 grigo-check@8011`. Turn the checker on
again when publishing resumes. Use the original control database, stack, AWS account
and region. Preserve the DB and journal until verified.
After RDS cutover, load both environment files through the service manager for
the checker and recovery commands as described in [the cutover guide](../postgres/web.md).
Run `python -m packages.edge_recovery SITE_ID --check` to inspect the reservation
without changing application records or edge pointers.

| Result | Operator action |
| --- | --- |
| `state=waiting` | Wait five minutes from reservation, then check again. |
| `state=idle` | No outstanding reservation. Still compare the public version with history. |
| `state=unwritten` or `state=original` | No batch was journalled or every key matches its original value. Clear the interrupted request as below. |
| `state=target` | The new pointers are visible, but the activation transaction did not commit. Roll back as below. |
| Nonzero exit | Keep publishers stopped. Check the configured DB and stack, alias ownership, the recorded generation and every original and live key. Resolve unexpected values manually. |

The CLI reports fixed local reasons only. “Wait five minutes after reservation”
means the grace period is still active. “Rollback not confirmed” means an edge
write was attempted. Keep the journal and inspect all keys with `--check` before
retrying. Provider and database exception messages are withheld.

With publishers still stopped, run `python -m packages.edge_recovery SITE_ID`.
It rechecks the reservation and all aliases before a conditional rollback.
Confirmation releases the reservation and fails the pending publication.
After a timeout, inspect again before retrying. A changed ETag, mixed pointers
or uncertain ownership must never be overridden. The normal AWS publication
deadline (180 seconds) has already passed when recovery starts, so the tool
never activates an interrupted request.

1. Repeat `--check` and expect `state=idle`. After propagation compare the
   primary and alias `/__published.json` release IDs, home and additional pages
   with the last committed history entry. A new, previously unused name should
   serve no site. Keep unrelated sites online during this check.
2. Resume publishing only after comparison. Replaying the original body and
   idempotency key returns the original receipt. Poll that request ID to see
   `failed`. The previous generation stays active.
3. Have the owner review the intended pages again and publish with a fresh key.
   Repeating that approval with the same fresh key must leave exactly one new
   history entry and the same release ID on every alias.

Rehearse locally with `python -m pytest -q tests/test_edge_recovery.py`.
The test stops a child process after the pointer switch, checks the persisted
SQLite state, rolls back and republishes. A local file substitutes for KVS.
Actual DNS propagation, HTTPS and S3 content still require an isolated environment.

For a withdrawn site, use `python -m packages.edge_recovery SITE_ID --release-alias SLUG`
to relinquish a secondary address. DNS continues to point to the shared edge.
Verify the hostname returns no content before resuming writes.
Accounts can own ten sites, each with five addresses including its primary.
When forms are open on a site's home page, `GRIGO_FORMS_API_ORIGIN` is required so
`/__published.json` includes both `formVersion` and a validated `formsApi` origin
(staging fails with `PublishError` if `GRIGO_FORMS_API_ORIGIN` is unset). The runtime API
and EC2 gateway accept credential-free cross-origin `OPTIONS`/`POST /sites/{siteId}/submissions`
only from registered `https://<slug>.grigo.site` aliases bound to that `siteId`. Closing forms
stops intake in the DB immediately even if CDN snapshot refresh fails. Existing static sites
that already had forms open before this release must be republished or have their form switch
toggled off and back on once to write `formVersion` and `formsApi` into `/__published.json`.

## Cutover and recovery

The service verifies the shell and required files, stores checksum-verified
immutable artifacts and creates only the requested exact A and AAAA aliases.
The final conditional KVS update selects all aliases of a site at once.
The viewer-request function restricts the public path and resolves both
the site snapshot and runtime build before S3. Only content-addressed Next static assets use immutable caching on new uploads.
HTML, section files and the site snapshot use no-store. DNS and
edge changes propagate asynchronously. A newly created alias can answer 404
before activation. It cannot read another site's files. A failed switch may
leave an unused alias pointing at this distribution.

For a publication fault, restore the approved generation using the existing
release history and verify its hostname, title and pages. For a closed site
the KVS entry retains ownership and drops the release pointer. Wait for edge
propagation and verify a 404. If the process dies between the KVS switch and
database commit, compare the public snapshot releaseId to the control history
and run the interrupted switch procedure above before republishing the desired generation. Preserve both
the Studio database and its attachment directory during recovery.

Before retiring an isolated stack, inventory and remove only its confirmed
test aliases after explicit approval. Keep unrelated DNS, validation CNAMEs,
production distribution and origin intact. The bucket retention policy
preserves uploaded versions. A wildcard certificate and CloudFront alias
do not create a wildcard Route 53 record.
