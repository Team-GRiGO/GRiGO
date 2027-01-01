# Local plan only. No SSM lookup, credentials, or cloud changes.
mock_provider "aws" {}

variables {
  account_id    = "000000000000"
  target_origin = "https://dexampleonly1.cloudfront.net/"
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
      length(aws_codebuild_project.e2e.environment[0].environment_variable) == 2 &&
      length([for v in aws_codebuild_project.e2e.environment[0].environment_variable : v if(
        v.name == "GRIGO_E2E_VIEWER" && v.type == "PARAMETER_STORE" && v.value == "/grigo/e2e/viewer/dexampleonly1"
      )]) == 1
    )
    error_message = "Only the dedicated SSM name may be included in the project."
  }
}

run "no_secret_for_other_hosts" {
  command = plan
  variables {
    target_origin = "https://isolated.example:8443"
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
  }
  expect_failures = [var.target_origin]
}

run "no_port_override" {
  command = plan
  variables {
    target_origin = "https://dexampleonly1.cloudfront.net:8443"
  }
  expect_failures = [var.target_origin]
}

run "production_remains_blocked" {
  command = plan
  variables {
    target_origin = "https://API.grigo.site.:443"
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
      })).env["exported-variables"]) == "GRIGO_E2E_TOTAL"
    )
    error_message = "The rendered buildspec must export only the browser test count."
  }
}
