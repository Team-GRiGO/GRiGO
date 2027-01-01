# Manual AWS smoke

The usual three GitHub browser shards and required `checks` job stay in
`ci.yml`. This CodeBuild project only runs from the separate manual
`AWS E2E smoke` workflow for a trusted `main` or `develop` revision.

1. Before enabling the AWS role, protect GitHub environment `e2e-aws`
   with required team review and a branch allowlist for those two branches.
2. Review the isolated HTTPS target, DNS, redirects and `/release.txt`.
   The first field must contain the full SHA deployed there. The checks for
   known production hostnames cannot prove that another host is isolated.
3. Review the Terraform plan and apply only after approval. Refresh existing
   projects too, as the buildspec is embedded in the project configuration.
   Set `AWS_E2E_ROLE_ARN` and `AWS_E2E_PROJECT` in the protected environment.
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
HTTPS address. This runner never signs cookies or provisions the target.

- Before enabling the project, the release owner (Snoopykid) stores a
  short-lived cookie set as a **SecureString** in Seoul. For a host of the
  form `dexampleonly1.cloudfront.net`, the exact parameter name is
  `/grigo/e2e/viewer/dexampleonly1`. Use the dedicated distribution's host
  prefix, not its distribution ID. The project uses [PARAMETER_STORE](https://docs.aws.amazon.com/codebuild/latest/APIReference/API_EnvironmentVariable.html)
  with that name. Only its build role receives [ssm:GetParameters](https://docs.aws.amazon.com/systems-manager/latest/userguide/sysman-paramstore-access.html)
  on that single ARN. No KMS grant is added. Use the default SSM key or
  review any separate key access before proceeding.
- The JSON object has four string fields, `CloudFront-Policy`,
  `CloudFront-Signature`, `CloudFront-Key-Pair-Id` and
  `CloudFront-Hash-Algorithm` (`SHA256`). Use one custom policy statement
  with resource `https://<distribution-host>/*` and `DateLessThan` in epoch
  seconds. Expire it within the approved run window and the target lifetime,
  at most seven days. Never put values or a signing key in Terraform, build
  overrides, GitHub variables, command arguments, or reports. Other hosts
  receive neither a viewer parameter nor a grant.
- The project fetches only the current tips of `main` and `develop`.
  A stale SHA stops before installation. If the branch has moved, review
  and deploy the new head before launching a new workflow. Keep both
  branches, the CodeBuild project, and the ability to override a buildspec
  restricted to trusted maintainers. CodeBuild substitutes the secret at
  runtime, so the project and reviewed test source are trusted.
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
