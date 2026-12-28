terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region              = "ap-northeast-2"
  allowed_account_ids = ["143797622252"]
}

data "aws_instance" "alpha" {
  instance_id = "i-028178a5a6b688ec0"

  lifecycle {
    postcondition {
      condition     = self.instance_state == "running" && self.iam_instance_profile != "" && self.public_ip != ""
      error_message = "Check alpha instance state, public origin address and IAM instance profile before deployment."
    }
  }
}

output "alpha_inventory" {
  value = {
    instance_type   = data.aws_instance.alpha.instance_type
    security_groups = data.aws_instance.alpha.vpc_security_group_ids
    origin_dns      = data.aws_instance.alpha.public_dns
  }
}
