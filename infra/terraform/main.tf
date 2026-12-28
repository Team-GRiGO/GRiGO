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
  allowed_account_ids = [var.account_id]
}

data "aws_instance" "alpha" {
  instance_id = var.instance_id

  lifecycle {
    postcondition {
      condition     = self.instance_state == "running" && self.iam_instance_profile != "" && self.public_ip != ""
      error_message = "Check alpha instance state, public origin address and IAM instance profile before deployment."
    }
  }
}
