# Plan-only, local mock. No real providers, credentials or target.
mock_provider "aws" {}

variables {
  account_id            = "000000000000"
  viewer_public_key_pem = "-----BEGIN PUBLIC KEY-----\nVGVzdA==\n-----END PUBLIC KEY-----"
}

run "empty_bootstrap_is_closed" {
  command = plan

  assert {
    condition = (
      aws_cloudfront_public_key.viewer.encoded_key == "${var.viewer_public_key_pem}\n" &&
      aws_cloudfront_public_key.viewer.name == "grigo-e2e-${substr(sha256(aws_cloudfront_public_key.viewer.encoded_key), 0, 32)}" &&
      length(aws_cloudfront_key_group.viewer.items) == 1
    )
    error_message = "The single trusted viewer key must have a name derived from its canonical PEM."
  }

  assert {
    condition     = !aws_cloudfront_distribution.target.enabled && length(aws_s3_object.asset) == 0 && length(aws_s3_bucket_policy.target) == 0
    error_message = "An unpublished distribution must be disabled and empty."
  }
  assert {
    condition = (
      aws_s3_bucket_public_access_block.target.block_public_acls &&
      aws_s3_bucket_public_access_block.target.ignore_public_acls &&
      aws_s3_bucket_public_access_block.target.block_public_policy &&
      aws_s3_bucket_public_access_block.target.restrict_public_buckets &&
      aws_cloudfront_origin_access_control.target.signing_behavior == "always" &&
      aws_cloudfront_origin_access_control.target.signing_protocol == "sigv4"
    )
    error_message = "S3 must stay private and CloudFront must sign every origin request."
  }
  assert {
    condition = (
      length(aws_cloudfront_distribution.target.ordered_cache_behavior) == 0 &&
      aws_cloudfront_distribution.target.default_cache_behavior[0].viewer_protocol_policy == "https-only" &&
      toset(aws_cloudfront_distribution.target.default_cache_behavior[0].allowed_methods) == toset(["GET", "HEAD"]) &&
      aws_cloudfront_distribution.target.default_cache_behavior[0].cache_policy_id == "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" &&
      length(aws_cloudfront_distribution.target.default_cache_behavior[0].trusted_key_groups) == 1 &&
      length(aws_cloudfront_distribution.target.default_cache_behavior[0].function_association) == 1
    )
    error_message = "Every request must pass the signed-only HTTPS behavior and viewer guard."
  }
  assert {
    condition = (
      strcontains(local.csp, "default-src 'none'") &&
      strcontains(local.csp, "connect-src 'self'") &&
      strcontains(local.csp, "form-action 'none'") &&
      !strcontains(local.csp, "https:") &&
      !strcontains(local.csp, "script-src 'self' 'unsafe-inline'")
    )
    error_message = "The target cannot call external APIs or load third-party resources."
  }
}

run "rotated_pem_gets_a_distinct_name" {
  command = plan
  variables {
    viewer_public_key_pem = "-----BEGIN PUBLIC KEY-----\r\nTmV3\r\n-----END PUBLIC KEY-----\r\n"
  }
  assert {
    condition = (
      aws_cloudfront_public_key.viewer.encoded_key == "-----BEGIN PUBLIC KEY-----\nTmV3\n-----END PUBLIC KEY-----\n" &&
      aws_cloudfront_public_key.viewer.name == "grigo-e2e-${substr(sha256(aws_cloudfront_public_key.viewer.encoded_key), 0, 32)}" &&
      aws_cloudfront_public_key.viewer.name != "grigo-e2e-${substr(sha256("-----BEGIN PUBLIC KEY-----\nVGVzdA==\n-----END PUBLIC KEY-----\n"), 0, 32)}"
    )
    error_message = "A new key needs a distinct name so both keys can coexist while the group changes."
  }
}

run "reject_invalid_key" {
  command = plan
  variables {
    viewer_public_key_pem = "not a public key"
  }
  expect_failures = [var.viewer_public_key_pem]
}

run "reject_unbound_review" {
  command = plan
  variables {
    manifest_sha256 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
  expect_failures = [aws_cloudfront_distribution.target]
}
