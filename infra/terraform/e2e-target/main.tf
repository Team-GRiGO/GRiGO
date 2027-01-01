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
    error_message = "Supply the isolated target account."
  }
}

variable "viewer_public_key_pem" {
  description = "Dedicated CloudFront verification key. Never provide a signing key or a cookie."
  type        = string
  validation {
    condition     = can(regex("^-----BEGIN PUBLIC KEY-----\n[A-Za-z0-9+/=\n]+\n-----END PUBLIC KEY-----$", trimspace(replace(var.viewer_public_key_pem, "\r", ""))))
    error_message = "Only a PEM-encoded public key is accepted."
  }
}

variable "release_sha" {
  description = "Empty for the disabled bootstrap distribution. Set together with manifest_sha256."
  type        = string
  default     = ""
  validation {
    condition     = var.release_sha == "" || can(regex("^[a-f0-9]{40}$", var.release_sha))
    error_message = "Use the full approved Git commit."
  }
}

variable "manifest_sha256" {
  description = "Independently reviewed digest printed by prepare.py."
  type        = string
  default     = ""
  validation {
    condition     = var.manifest_sha256 == "" || can(regex("^[a-f0-9]{64}$", var.manifest_sha256))
    error_message = "Use the complete reviewed SHA256."
  }
}

provider "aws" {
  region              = "ap-northeast-2"
  allowed_account_ids = [var.account_id]
}

# Do not restart the clock on refresh, publishing, or repeated applies.
resource "terraform_data" "window" {
  input = timestamp()
  lifecycle {
    ignore_changes = [input]
  }
}

locals {
  expires    = timeadd(terraform_data.window.output, "168h")
  name       = aws_s3_bucket.target.bucket
  viewer_pem = "${trimspace(replace(var.viewer_public_key_pem, "\r", ""))}\n"
  publish    = var.release_sha != ""
  folder     = "${path.module}/.review/${var.release_sha}"
  prefix     = local.publish ? "studio/${var.release_sha}" : "disabled"
  manifest   = local.publish ? file("${local.folder}/manifest.json") : "{}"
  files      = try(tomap(jsondecode(local.manifest).files), tomap({}))
  hashes     = try(tolist(jsondecode(local.manifest).scripts), [])
  # Never evaluate a filesystem expression for an unrecognized manifest key.
  approved = {
    for key, sha in local.files : key => sha if(
      contains(["index.html", "release.txt", "v1/auth/me", "apple-icon.png", "icon.svg", "favicon.ico", "grigo-chatbot-icon.png"], key) ||
      can(regex("^_next/static/(css/[a-f0-9]+[.]css|chunks/(app/(page|layout|error|global-error)-|[a-zA-Z0-9-]+[.-])[a-f0-9]+[.]js)$", key))
    )
  }
  types = {
    "html" = "text/html; charset=utf-8"
    "js"   = "text/javascript; charset=utf-8"
    "css"  = "text/css; charset=utf-8"
    "txt"  = "text/plain; charset=utf-8"
    "svg"  = "image/svg+xml"
    "png"  = "image/png"
    "ico"  = "image/x-icon"
  }
  guard = templatefile("${path.module}/guard.js.tftpl", {
    paths   = jsonencode([for key in keys(local.approved) : "/${key}"])
    expires = jsonencode(local.expires)
  })
  csp = join("; ", [
    "default-src 'none'", "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'",
    "script-src 'self' ${join(" ", [for hash in local.hashes : "'sha256-${hash}'"])}",
    "style-src 'self' 'unsafe-inline'", "img-src 'self' data:", "font-src 'self' data:",
    "connect-src 'self'", "worker-src 'none'"
  ])
}

resource "aws_s3_bucket" "target" {
  bucket_prefix = "grigo-e2e-"
  force_destroy = false
}

resource "aws_s3_bucket_public_access_block" "target" {
  bucket                  = local.name
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "target" {
  bucket = local.name
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "target" {
  bucket = local.name
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "target" {
  bucket = local.name
  rule {
    id     = "expire-smoke-assets"
    status = "Enabled"
    filter {
      prefix = "studio/"
    }
    expiration {
      days = 7
    }
  }
}

resource "aws_cloudfront_public_key" "viewer" {
  name        = "grigo-e2e-${substr(sha256(local.viewer_pem), 0, 32)}"
  encoded_key = local.viewer_pem
  # The stable key group must stop referencing the old key before its deletion.
  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_cloudfront_key_group" "viewer" {
  name  = local.name
  items = [aws_cloudfront_public_key.viewer.id]
}

resource "aws_cloudfront_origin_access_control" "target" {
  name                              = local.name
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_function" "guard" {
  name    = local.name
  runtime = "cloudfront-js-2.0"
  comment = "E2E signed Studio entry and static dependencies only"
  publish = true
  code    = local.guard
  lifecycle {
    precondition {
      condition     = length(local.guard) < 10000
      error_message = "The reviewed file allowlist is too large."
    }
  }
}

resource "aws_cloudfront_response_headers_policy" "target" {
  name = local.name
  security_headers_config {
    content_security_policy {
      content_security_policy = local.csp
      override                = true
    }
    content_type_options {
      override = true
    }
    frame_options {
      frame_option = "DENY"
      override     = true
    }
    referrer_policy {
      referrer_policy = "no-referrer"
      override        = true
    }
    strict_transport_security {
      access_control_max_age_sec = 604800
      override                   = true
    }
  }
  custom_headers_config {
    items {
      header   = "Cache-Control"
      value    = "no-store"
      override = true
    }
    items {
      header   = "X-Robots-Tag"
      value    = "noindex, nofollow, noarchive"
      override = true
    }
    items {
      header   = "X-DNS-Prefetch-Control"
      value    = "off"
      override = true
    }
  }
}

resource "aws_cloudfront_distribution" "target" {
  enabled             = local.publish
  default_root_object = "index.html"
  price_class         = "PriceClass_200"
  comment             = "Temporary Studio landing smoke only"
  origin {
    domain_name              = aws_s3_bucket.target.bucket_regional_domain_name
    origin_id                = "private-studio"
    origin_path              = "/${local.prefix}"
    origin_access_control_id = aws_cloudfront_origin_access_control.target.id
  }
  default_cache_behavior {
    target_origin_id           = "private-studio"
    viewer_protocol_policy     = "https-only"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    trusted_key_groups         = [aws_cloudfront_key_group.viewer.id]
    cache_policy_id            = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" # Managed-CachingDisabled
    response_headers_policy_id = aws_cloudfront_response_headers_policy.target.id
    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.guard.arn
    }
  }
  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }
  viewer_certificate {
    cloudfront_default_certificate = true
  }
  lifecycle {
    precondition {
      condition = local.publish ? (
        timecmp(plantimestamp(), local.expires) < 0 &&
        sha256(local.manifest) == var.manifest_sha256 && length(local.files) == length(local.approved) &&
        try(jsondecode(local.manifest).sha == var.release_sha, false) &&
        alltrue([for path in ["index.html", "release.txt", "v1/auth/me"] : contains(keys(local.files), path)]) &&
        length(local.hashes) > 0 && alltrue([for hash in local.hashes : can(regex("^[a-zA-Z0-9+/]{43}=$", hash))]) &&
        length(local.csp) < 1750
      ) : var.manifest_sha256 == ""
      error_message = "The release is expired or missing its reviewed manifest, entry files, or script hashes."
    }
    postcondition {
      condition     = !local.publish || try(jsondecode(local.manifest).origin == "https://${self.domain_name}", false)
      error_message = "Only a Studio build for this exact distribution may be served."
    }
  }
}

resource "aws_s3_bucket_policy" "target" {
  # Wait for the exact bucket and distribution ARNs before policy validation.
  count  = local.publish ? 1 : 0
  bucket = local.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [aws_s3_bucket.target.arn, "${aws_s3_bucket.target.arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Effect    = "Allow"
        Principal = { Service = "cloudfront.amazonaws.com" }
        Action    = "s3:GetObject"
        Resource  = "${aws_s3_bucket.target.arn}/${local.prefix}/*"
        Condition = {
          StringEquals = { "AWS:SourceArn" = aws_cloudfront_distribution.target.arn }
          DateLessThan = { "aws:CurrentTime" = local.expires }
        }
      }
    ]
  })
  depends_on = [aws_s3_bucket_public_access_block.target, aws_s3_bucket_ownership_controls.target]
}

resource "aws_s3_object" "asset" {
  for_each = local.approved
  bucket   = local.name
  key      = "${local.prefix}/${each.key}"
  # Capture the reviewed bytes in the plan instead of reopening paths at apply.
  content_base64         = sensitive(filebase64("${local.folder}/files/${each.key}"))
  source_hash            = each.value
  content_type           = each.key == "v1/auth/me" ? "application/json" : lookup(local.types, reverse(split(".", each.key))[0], "")
  cache_control          = "no-store"
  server_side_encryption = "AES256"
  lifecycle {
    precondition {
      condition = (
        filesha256("${local.folder}/files/${each.key}") == each.value &&
        (each.key == "release.txt" ? trimspace(file("${local.folder}/files/release.txt")) == var.release_sha : true) &&
        (each.key == "v1/auth/me" ? file("${local.folder}/files/v1/auth/me") == "{}" : true)
      )
      error_message = "The staged bytes, Git revision or anonymous reply changed after review."
    }
  }
  depends_on = [aws_s3_bucket_policy.target, aws_s3_bucket_server_side_encryption_configuration.target, aws_s3_bucket_lifecycle_configuration.target]
}

output "target_origin" {
  value = "https://${aws_cloudfront_distribution.target.domain_name}"
}

output "viewer_distribution_id" {
  value = aws_cloudfront_distribution.target.id
}

output "viewer_key_id" {
  value = aws_cloudfront_public_key.viewer.id
}

output "expires_at" {
  value = local.expires
}

output "release_sha" {
  value = var.release_sha
}
