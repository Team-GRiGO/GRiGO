variable "account_id" {
  type      = string
  sensitive = true
  nullable  = false
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "Supply a 12-digit AWS account ID."
  }
}

variable "instance_id" {
  type      = string
  sensitive = true
  nullable  = false
  validation {
    condition     = can(regex("^i-([0-9a-f]{8}|[0-9a-f]{17})$", var.instance_id))
    error_message = "Supply an EC2 instance ID."
  }
}

variable "app_security_group_id" {
  type      = string
  sensitive = true
  nullable  = false
  validation {
    condition     = can(regex("^sg-([0-9a-f]{8}|[0-9a-f]{17})$", var.app_security_group_id))
    error_message = "Supply a security group ID."
  }
}

variable "postgres" {
  description = "Resource names required when enable_postgres is true."
  type = object({
    subnet_group_name         = string
    security_group_name       = string
    identifier                = string
    username                  = string
    final_snapshot_identifier = string
  })
  sensitive = true
  default   = null
}
