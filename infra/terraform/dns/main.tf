terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

variable "account_id" {
  type      = string
  sensitive = true
  nullable  = false
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "Specify the deployment account."
  }
}

provider "aws" {
  region              = "ap-northeast-2"
  allowed_account_ids = [var.account_id]
}

variable "inventory_confirmed" {
  type    = bool
  default = false
}

variable "cloudfront_ipv6" {
  type     = bool
  nullable = false
}

variable "records" {
  type = map(object({
    ttl    = number
    values = set(string)
  }))
  nullable = false
  validation {
    condition = alltrue([for k, r in var.records :
      can(regex("^(@|[a-z0-9_*-]+([.][a-z0-9_-]+)*) (CNAME|MX|TXT|SRV|A|AAAA|CAA|NS)$", k)) &&
      !startswith(k, "@ A") && !contains(["@ NS", "@ CNAME"], k) &&
      !strcontains(k, "grigo.site ") && r.ttl > 0 && floor(r.ttl) == r.ttl &&
      length(r.values) > 0 && alltrue([for value in r.values : trimspace(value) != ""]) &&
      (!endswith(k, " CNAME") || length(r.values) == 1)
    ])
    error_message = "Use relative names and uppercase types. Apex addresses and delegation are managed separately."
  }
}

locals {
  domain       = "grigo.site"
  distribution = try(trimsuffix(one(var.records["api CNAME"].values), "."), "")
}

resource "aws_route53_zone" "public" {
  name          = local.domain
  force_destroy = false
  lifecycle {
    prevent_destroy = true
    precondition {
      condition = var.inventory_confirmed && try(
        can(regex("^d[a-z0-9]+[.]cloudfront[.]net$", local.distribution)) &&
        length(var.records["origin CNAME"].values) == 1 &&
        length([for k, r in var.records : k if endswith(k, " CNAME") && anytrue([for v in r.values : endswith(trimsuffix(v, "."), ".acm-validations.aws")])]) >= 2,
        false
      )
      error_message = "Reconcile all Gabia records, api, origin and ACM validations before creating the zone."
    }
  }
}

resource "aws_route53_record" "existing" {
  for_each        = var.records
  zone_id         = aws_route53_zone.public.zone_id
  name            = split(" ", each.key)[0] == "@" ? local.domain : "${split(" ", each.key)[0]}.${local.domain}"
  type            = split(" ", each.key)[1]
  ttl             = each.value.ttl
  records         = each.value.values
  allow_overwrite = false
}

resource "aws_route53_record" "apex" {
  for_each        = toset(var.cloudfront_ipv6 ? ["A", "AAAA"] : ["A"])
  zone_id         = aws_route53_zone.public.zone_id
  name            = local.domain
  type            = each.key
  allow_overwrite = false
  alias {
    name                   = local.distribution
    zone_id                = "Z2FDTNDATAQYW2"
    evaluate_target_health = false
  }
}

output "gabia_nameservers" {
  value      = aws_route53_zone.public.name_servers
  depends_on = [aws_route53_record.existing, aws_route53_record.apex]
}
