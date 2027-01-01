terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

variable "account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "Use the 12-digit account for the isolated CodeBuild project."
  }
}

variable "target_origin" {
  description = "HTTPS origin of the isolated AWS test deployment with a release.txt commit marker."
  type        = string
  validation {
    condition = (
      can(regex("^https://[A-Za-z0-9.-]+(:[0-9]+)?/?$", var.target_origin)) &&
      !can(regex("^https://((api|www|origin)[.])?grigo[.]site[.]*(:[0-9]+)?/?$", lower(var.target_origin))) &&
      (!can(regex("^https://([a-z0-9.-]+[.])?cloudfront[.]net[.]*(:[0-9]+)?/?$", lower(var.target_origin))) ||
      can(regex("^https://d[a-z0-9]{6,50}[.]cloudfront[.]net/?$", var.target_origin)))
    )
    error_message = "Use the isolated AWS HTTPS origin, never the production GRiGO origin."
  }
}

variable "release_sha" {
  description = "Approved release_sha from the signed Studio target. Leave empty only for other origins."
  type        = string
  default     = ""
  validation {
    condition     = var.release_sha == "" || can(regex("^[a-f0-9]{40}$", var.release_sha))
    error_message = "Use the complete reviewed Git commit SHA."
  }
}

provider "aws" {
  region              = "ap-northeast-2"
  allowed_account_ids = [var.account_id]
}

locals {
  name             = "grigo-e2e"
  project_arn      = "arn:aws:codebuild:ap-northeast-2:${var.account_id}:project/${local.name}"
  distribution     = try(regex("^https://(d[a-z0-9]{6,50})[.]cloudfront[.]net/?$", var.target_origin)[0], null)
  viewer_parameter = local.distribution == null ? null : "/grigo/e2e/viewer/${local.distribution}"
  viewer_permissions = local.viewer_parameter == null ? [] : [{
    Effect   = "Allow"
    Action   = "ssm:GetParameters"
    Resource = "arn:aws:ssm:ap-northeast-2:${var.account_id}:parameter${local.viewer_parameter}"
  }]
}

resource "aws_cloudwatch_log_group" "e2e" {
  name              = "/aws/codebuild/${local.name}"
  retention_in_days = 14
}

resource "aws_codebuild_report_group" "e2e" {
  name = local.name
  type = "TEST"
  export_config {
    type = "NO_EXPORT"
  }
}

resource "aws_iam_role" "build" {
  name = "grigo-codebuild-e2e"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "codebuild.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = { StringEquals = { "aws:SourceAccount" = var.account_id, "aws:SourceArn" = local.project_arn } }
    }]
  })
}

resource "aws_iam_role_policy" "build" {
  role = aws_iam_role.build.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.e2e.arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["codebuild:CreateReport", "codebuild:UpdateReport", "codebuild:BatchPutTestCases"]
        Resource = aws_codebuild_report_group.e2e.arn
      }
    ], local.viewer_permissions)
  })
}

resource "aws_codebuild_project" "e2e" {
  name           = local.name
  service_role   = aws_iam_role.build.arn
  build_timeout  = 10
  queued_timeout = 5
  artifacts {
    type = "NO_ARTIFACTS"
  }
  environment {
    compute_type = "BUILD_GENERAL1_SMALL"
    image        = "aws/codebuild/standard:7.0"
    type         = "LINUX_CONTAINER"
    environment_variable {
      name  = "GRIGO_E2E_TARGET_ORIGIN"
      value = var.target_origin
    }
  }
  source {
    type = "NO_SOURCE"
    buildspec = templatefile("${path.module}/buildspec.yml", {
      report_group_arn = aws_codebuild_report_group.e2e.arn
      target_origin    = var.target_origin
      signed           = local.viewer_parameter != null
      release_sha      = var.release_sha
      viewer_parameter = local.viewer_parameter == null ? "" : local.viewer_parameter
    })
  }
  lifecycle {
    precondition {
      condition     = (local.viewer_parameter != null) == (var.release_sha != "")
      error_message = "Pin release_sha for the CloudFront target only."
    }
  }
  logs_config {
    cloudwatch_logs {
      group_name = aws_cloudwatch_log_group.e2e.name
    }
  }
  depends_on = [aws_iam_role_policy.build]
}

resource "aws_iam_role" "github" {
  name = "grigo-github-e2e"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = "arn:aws:iam::${var.account_id}:oidc-provider/token.actions.githubusercontent.com" }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = { StringEquals = {
        "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
        "token.actions.githubusercontent.com:sub"                 = "repo:Team-GRiGO@373029988/GRiGO@1509701826:environment:e2e-aws"
        "token.actions.githubusercontent.com:repository_owner_id" = "373029988"
        "token.actions.githubusercontent.com:repository_id"       = "1509701826"
        "token.actions.githubusercontent.com:ref"                 = ["refs/heads/main", "refs/heads/develop"]
        "token.actions.githubusercontent.com:workflow"            = "AWS E2E smoke"
      } }
    }]
  })
}

resource "aws_iam_role_policy" "github" {
  role = aws_iam_role.github.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["codebuild:StartBuild", "codebuild:BatchGetBuilds", "codebuild:StopBuild"]
        Resource = local.project_arn
      },
      {
        Effect   = "Allow"
        Action   = "codebuild:BatchGetReports"
        Resource = aws_codebuild_report_group.e2e.arn
      }
    ]
  })
}

output "github_e2e_role_arn" {
  value = aws_iam_role.github.arn
}

output "github_e2e_project" {
  value = aws_codebuild_project.e2e.name
}

output "github_e2e_release_sha" {
  value = var.release_sha
}
