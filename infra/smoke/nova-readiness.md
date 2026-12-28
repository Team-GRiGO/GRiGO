# Nova and deployment readiness

Status: preparation only; no production deployment or application-level live invocation.

The team Bedrock Converse client accepts `GRIGO_AI_MODE=real`,
`GRIGO_AI_REGION=ap-northeast-2`, and
`GRIGO_AI_MODEL=global.amazon.nova-2-lite-v1:0`. The default `bearer` mode uses
`AWS_BEARER_TOKEN_BEDROCK`; `GRIGO_AI_AUTH=iam` uses boto3's credential chain
and is intended for an ECS task role. IAM mode rejects a configured Bedrock
bearer token. This path has mock tests only; the deployed role and network still
need a real invocation. Do not commit credentials or put them in frontend variables.

For a controlled local test, `python infra/smoke/check_nova_config.py` checks
the current process environment without showing the values or contacting AWS.
It exits 1 for missing or invalid settings. It does not load `.env`, validate a
token, invoke a model, or establish that the deployment is production-ready.

The account's Playground returned Korean text using this inference profile;
that does not prove the application's identity, network or structured output.
Use synthetic data for an application-level check, then record model ID, token
usage, latency, validation outcome, and any retries. A generation can invoke
the provider twice. Never log prompts, responses, or credentials.

The local SQLite job quota is an opt-in experiment. It cannot enforce a shared
limit across ECS tasks or survive task replacement without durable shared state.
Before serving real users, implement atomic shared limits including retries and
edits and test concurrent requests. A budget alert is not a spending cap.

The control API currently imports packages.local, which explicitly states it is
for loopback development only and stores state in SQLite. Do not expose this
implementation as production before authentication, durable storage and TLS
origin routing have been reviewed. Final hostnames and OAuth settings are pending
the team.

Restoring the previous code and disabling real AI mode returns to mock behavior.

## Pending infrastructure checks (2026-12-27)

- Seoul EC2 On-Demand G and VT quota increase from 0 to 4 vCPU was submitted.
  The service team is reviewing the request.
  It is not approved and no GPU instance was launched by this request.
- Identity Center users have been assigned the Nova test permission set per
  the account owner's report. Await a team member's actual invocation result;
  the assignment alone does not prove cross-region inference is authorized.
- Confirm the team's agreed hostname, DNS authority, OAuth provider settings,
  and secure credential delivery before configuring callback or public origins.
- Once the GPU quota is approved, identify the specific model and measure VRAM,
  throughput and latency before selecting and launching a paid instance. EC2
  instance availability is separate from quota approval.

## Local configuration

Replace ACCOUNT_ID in bedrock-nova-short-term.json only in a private copy
outside the checkout. Verify the account and inference profile before use.
Keep support case numbers in the support console.

Copy ../terraform/terraform.tfvars.example to ../terraform/terraform.tfvars
if you have no local settings. Use the expected account and instance IDs,
and an application security group dedicated to the intended clients. The
database rule grants access to every member of that group. Supply the
postgres object before enabling the database. Keep the account allowlist
and instance membership check in place. Do not share plans, state or logs.
