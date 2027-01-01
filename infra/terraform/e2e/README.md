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

For a local check with synthetic AWS replies and no live browser requests, run
`python -m pytest -q tests/test_codebuild_e2e.py`. This also covers cancellation
while waiting for the final report and rejection of partial results.
