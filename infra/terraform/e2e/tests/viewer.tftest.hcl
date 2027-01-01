# Local plan only. No SSM lookup, credentials, or cloud changes.
mock_provider "aws" {}

variables {
  account_id    = "000000000000"
  target_origin = "https://dexampleonly1.cloudfront.net/"
  release_sha   = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
}

run "only_reviewed_github_deployments" {
  command = plan
  assert {
    condition = jsondecode(aws_iam_role.github.assume_role_policy).Statement[0].Condition.StringEquals == {
      "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
      "token.actions.githubusercontent.com:sub"                 = "repo:Team-GRiGO@373029988/GRiGO@1509701826:environment:e2e-aws"
      "token.actions.githubusercontent.com:repository_owner_id" = "373029988"
      "token.actions.githubusercontent.com:repository_id"       = "1509701826"
      "token.actions.githubusercontent.com:ref"                 = ["refs/heads/main", "refs/heads/develop"]
      "token.actions.githubusercontent.com:workflow"            = "AWS E2E smoke"
    }
    error_message = "Pin the GitHub owner, repository, workflow, environment, branches and audience."
  }
}

run "one_parameter_for_the_distribution" {
  command = plan
  assert {
    condition = (
      length(local.viewer_permissions) == 1 &&
      local.viewer_permissions[0].Effect == "Allow" &&
      local.viewer_permissions[0].Action == "ssm:GetParameters" &&
      local.viewer_permissions[0].Resource == "arn:aws:ssm:ap-northeast-2:000000000000:parameter/grigo/e2e/viewer/dexampleonly1"
    )
    error_message = "The viewer must have exactly one named GetParameters grant."
  }
  assert {
    condition = (
      length(aws_codebuild_project.e2e.environment[0].environment_variable) == 1 &&
      one(aws_codebuild_project.e2e.environment[0].environment_variable).name == "GRIGO_E2E_TARGET_ORIGIN" &&
      output.github_e2e_release_sha == var.release_sha
    )
    error_message = "The viewer must not be injected before revision verification."
  }
}

run "signed_target_requires_a_release" {
  command = plan
  variables {
    release_sha = ""
  }
  expect_failures = [aws_codebuild_project.e2e]
}

run "signed_target_rejects_a_short_sha" {
  command = plan
  variables {
    release_sha = "abcdef0"
  }
  expect_failures = [var.release_sha]
}

run "no_secret_for_other_hosts" {
  command = plan
  variables {
    target_origin = "https://isolated.example:8443"
    release_sha   = ""
  }
  assert {
    condition = (
      local.viewer_parameter == null && length(local.viewer_permissions) == 0 &&
      length(aws_codebuild_project.e2e.environment[0].environment_variable) == 1 &&
      one(aws_codebuild_project.e2e.environment[0].environment_variable).name == "GRIGO_E2E_TARGET_ORIGIN"
    )
    error_message = "Non-CloudFront deployments must not receive viewer data or permissions."
  }
}

run "invalid_distribution_name" {
  command = plan
  variables {
    target_origin = "https://extra.dexampleonly1.cloudfront.net"
    release_sha   = ""
  }
  expect_failures = [var.target_origin]
}

run "no_port_override" {
  command = plan
  variables {
    target_origin = "https://dexampleonly1.cloudfront.net:8443"
    release_sha   = ""
  }
  expect_failures = [var.target_origin]
}

run "production_remains_blocked" {
  command = plan
  variables {
    target_origin = "https://API.grigo.site.:443"
    release_sha   = ""
  }
  expect_failures = [var.target_origin]
}

run "buildspec_only_exports_the_test_count" {
  command = plan
  assert {
    condition = (
      one(yamldecode(templatefile("${path.module}/buildspec.yml", {
        report_group_arn = "example-report"
        target_origin    = var.target_origin
        signed           = true
        release_sha      = var.release_sha
        viewer_parameter = local.viewer_parameter
      })).env["exported-variables"]) == "GRIGO_E2E_TOTAL"
    )
    error_message = "The rendered buildspec must export only the browser test count."
  }
}
