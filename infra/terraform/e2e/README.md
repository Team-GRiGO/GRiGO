# Manual AWS smoke

The usual three GitHub browser shards and required `checks` job stay in
`ci.yml`. This CodeBuild project only runs from the separate manual
`AWS E2E smoke` workflow for a trusted `main` or `develop` revision.

Changes to these two Terraform modules and their workflows also run
`aws-e2e-tests.yml` with read-only checkout permissions. It checks Python,
Node and Terraform plans with mock providers. It never requests a GitHub
OIDC token, reads a viewer secret, starts CodeBuild, or deploys a resource.

1. Before enabling the AWS role, protect GitHub environment `e2e-aws`
   with required independent review and a branch allowlist for those two
   branches. Exclude tags. The role independently requires that environment,
   the immutable repository and owner IDs, an exact branch ref, the workflow
   name `AWS E2E smoke` and the single audience `sts.amazonaws.com`.
   Reviewers must still inspect every workflow using the environment.
   See [AWS OIDC conditions](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_iam-condition-keys.html).
2. Review the isolated HTTPS target, DNS, redirects and `/release.txt`.
   The first field must contain the full SHA deployed there. The checks for
   known production hostnames cannot prove that another host is isolated.
3. Review the Terraform plan and apply only after approval. Refresh existing
   projects too, as the buildspec is embedded in the project configuration.
   Set `AWS_E2E_ROLE_ARN` and `AWS_E2E_PROJECT` in the protected environment.
   For CloudFront also set `AWS_E2E_RELEASE_SHA` to the module's
   `github_e2e_release_sha` output before enabling the workflow.
4. Select the matching branch in Actions and inspect the GitHub job summary.
   It shows the commit and run attempt with a link to that specific build.
   A green result requires the release markers, project, build ID and ARN,
   run metadata, report ARN and execution ID to agree. The [exported
   count](https://docs.aws.amazon.com/codebuild/latest/userguide/build-spec-ref.html#build-spec.env.exported-variables)
   from Playwright discovery must equal both the local passed count and the
   complete [CodeBuild report](https://docs.aws.amazon.com/codebuild/latest/APIReference/API_Report.html).
   A missing count can mean the project still has the previous buildspec.
5. On failure or cancellation, inspect the linked execution before retrying.
   Confirm it has stopped, correct the deployment or build configuration and
   rerun. Record timing and costs from the actual isolated execution.

## Signed Studio target

Use the [separate target module](../e2e-target/README.md) for an anonymous
Studio landing-page check. Set `target_origin` to the distribution's own
HTTPS address and pin `release_sha` to the full reviewed target revision.
Use the approved target and runner states. From the repository root with the
isolated account input configured, review a plan using the target outputs.

```powershell
$origin = terraform -chdir=infra/terraform/e2e-target output -raw target_origin
if ($LASTEXITCODE -ne 0 -or $origin -cnotmatch '^https://d[a-z0-9]{6,50}\.cloudfront\.net$') { throw 'Check isolated target' }
$revision = terraform -chdir=infra/terraform/e2e-target output -raw release_sha
if ($LASTEXITCODE -ne 0 -or $revision -cnotmatch '^[a-f0-9]{40}$') { throw 'Check approved release' }
terraform -chdir=infra/terraform/e2e plan "-var=target_origin=$origin" "-var=release_sha=$revision"
```

The GitHub workflow checks a configured environment SHA before checkout
and OIDC. Keep the variable empty only on legacy non-CloudFront projects.
The signed CodeBuild project independently requires its pinned revision,
even if the environment variable is missing. This runner never signs
cookies or provisions the target.

- Before enabling the project, the release owner (Snoopykid) stores a
  short-lived cookie set as a **SecureString** in Seoul. For a host of the
  form `dexampleonly1.cloudfront.net`, the exact parameter name is
  `/grigo/e2e/viewer/dexampleonly1`. Use the dedicated distribution's host
  prefix. Only the build role receives [ssm:GetParameters](https://docs.aws.amazon.com/systems-manager/latest/APIReference/API_GetParameters.html)
  on that single ARN. Use the default SSM key. The project has no viewer
  environment injection. Remove any old `GRIGO_E2E_VIEWER` project variable
  when reviewing the embedded buildspec update. After source verification
  the AWS CLI reads one version-1 SecureString into memory. A missing or
  replaced parameter fails the run without logging its value.
- The JSON object has four string fields, `CloudFront-Policy`,
  `CloudFront-Signature`, `CloudFront-Key-Pair-Id` and
  `CloudFront-Hash-Algorithm` (`SHA256`). Use one custom policy statement
  with resource `https://<distribution-host>/*` and `DateLessThan` in epoch
  seconds. Expire it within the approved run window and the target lifetime,
  at most seven days. Never put values or a signing key in Terraform, build
  overrides, GitHub variables, command arguments, or reports. Other hosts
  receive neither a viewer parameter nor a grant.
- The project fetches only the current tips of `main` and `develop`.
  A mismatched SHA stops before installation. After setup, signed runs
  recheck the embedded pin, HEAD, tracked files and remote tips before
  requesting decryption. If the branch has moved, review and deploy the
  new head, then update both the project pin and protected variable.
  Restrict both branches and the ability to start builds or override their
  buildspec to trusted maintainers. Reviewers must check the workflow and
  runner code at the exact approved commit.
- Git, dependency installation and Chrome setup run with an explicit
  environment allowlist and npm lifecycle scripts disabled. Only the two
  Playwright invocations receive the viewer among child commands. Counters
  run separately. The build exports only `GRIGO_E2E_TOTAL`.
- Expect the deployed SHA before and after the Studio check, a read-only
  prompt and a synthetic guest reply. Missing and invalid signatures must
  return 403 for the entry, marker and guest response. This does not test
  real login or persistence. The signed target cannot run FADMIN.
  After testing, stop issuing cookies, revoke target access and remove the
  temporary parameter. Removing it alone cannot revoke cookies already issued.

## Local regression

For a local check with synthetic AWS replies and no live browser requests, run
`python -m pytest -q tests/test_codebuild_e2e.py`. This also covers cancellation
while waiting for the final report and rejection of partial results.
Run `node --test infra/terraform/e2e/viewer.test.mjs` with Node 22 and the
locked test dependencies installed. In this module run `terraform fmt -check -recursive`,
`terraform init -backend=false`, `terraform validate` and `terraform test`.
The tests require Terraform 1.7+ and use plan-only mock providers. They do
not verify live SSM decryption, CloudFront authorization, costs, or cancellation.
