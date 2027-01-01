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

## Interrupted switch and alias maintenance

After five minutes, status polling, visibility requests and, for an approved
incident restore, the page checker (`workers.checks.main`) release abandoned
reservations when the batch was never journalled or every original key still
matches. Changed or unreadable pointers retain the recovery journal.

Route EDGE_RECOVERY_REQUIRED error logs to the on-call operator. The target
state indicates an acknowledged edge change without a committed DB release.

Stop all publishers and drain queued writes. Use the original control database,
stack, AWS account and region. After five minutes from reservation, run
`python -m packages.edge_recovery SITE_ID`. The command compares all KVS keys
with the pre-write journal, conditionally rolls the interrupted batch back,
and clears reservations and fails the pending request after confirmation.
Retry with a fresh key. Unexpected pointers require manual reconciliation
with the last committed release. Preserve the DB and journal until verified.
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
