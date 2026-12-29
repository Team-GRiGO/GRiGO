terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}
variable "account_id" {
  type = string
}
provider "aws" {
  region              = "ap-northeast-2"
  allowed_account_ids = [var.account_id]
}
locals {
  buckets  = toset(["artifacts", "uploads", "published"])
  services = toset(["control", "runtime"])
}
resource "aws_s3_bucket" "site" {
  for_each = local.buckets
  bucket   = "grigo-${var.account_id}-${each.key}"
  lifecycle {
    prevent_destroy = true
  }
}
resource "aws_s3_bucket_public_access_block" "private" {
  for_each                = aws_s3_bucket.site
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_versioning" "versions" {
  for_each = aws_s3_bucket.site
  bucket   = each.value.id
  versioning_configuration {
    status = "Enabled"
  }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "encrypted" {
  for_each = aws_s3_bucket.site
  bucket   = each.value.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}
resource "aws_ecr_repository" "api" {
  for_each             = local.services
  name                 = "grigo/${each.key}"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
}
resource "aws_ecs_cluster" "alpha" {
  name = "grigo-alpha"
}
resource "aws_cloudwatch_log_group" "api" {
  for_each          = local.services
  name              = "/grigo/alpha/${each.key}"
  retention_in_days = 14
}
