# Empty until the operator confirms a VPC, public subnets and an issued Seoul certificate.
variable "edge_network" {
  type = object({
    vpc_id          = string
    subnet_ids      = set(string)
    certificate_arn = string
  })
  default = null
  validation {
    condition = var.edge_network == null ? true : (
      length(var.edge_network.subnet_ids) == 2 &&
      can(regex("^arn:aws:acm:ap-northeast-2:[0-9]{12}:certificate/", var.edge_network.certificate_arn))
    )
    error_message = "Provide two public subnets and a Seoul ACM certificate."
  }
}

locals {
  edge = var.edge_network == null ? {} : { alpha = var.edge_network }
  routes = {
    control = ["/v1/*"]
    runtime = ["/auth/*", "/sites/*"]
  }
}

data "aws_subnet" "edge" {
  for_each = var.edge_network == null ? toset([]) : var.edge_network.subnet_ids
  id       = each.key
}

data "aws_ec2_managed_prefix_list" "cloudfront" {
  for_each = local.edge
  name     = "com.amazonaws.global.cloudfront.origin-facing"
}

resource "aws_security_group" "lb" {
  for_each = local.edge
  name     = "grigo-alpha-edge"
  vpc_id   = each.value.vpc_id
  ingress {
    protocol        = "tcp"
    from_port       = 443
    to_port         = 443
    prefix_list_ids = [data.aws_ec2_managed_prefix_list.cloudfront[each.key].id]
  }
}

resource "aws_security_group" "task" {
  for_each = var.edge_network == null ? toset([]) : local.services
  name     = "grigo-alpha-${each.key}"
  vpc_id   = var.edge_network.vpc_id
  ingress {
    protocol        = "tcp"
    from_port       = 8000
    to_port         = 8000
    security_groups = [aws_security_group.lb["alpha"].id]
  }
  egress {
    protocol    = "tcp"
    from_port   = 443
    to_port     = 443
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_vpc_security_group_egress_rule" "to_task" {
  for_each                     = aws_security_group.task
  security_group_id            = aws_security_group.lb["alpha"].id
  referenced_security_group_id = each.value.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}

resource "aws_lb" "edge" {
  for_each           = local.edge
  name               = "grigo-alpha-edge"
  internal           = false
  load_balancer_type = "application"
  subnets            = each.value.subnet_ids
  security_groups    = [aws_security_group.lb[each.key].id]
  lifecycle {
    precondition {
      condition     = length(toset([for s in data.aws_subnet.edge : s.availability_zone])) == 2 && alltrue([for s in data.aws_subnet.edge : s.vpc_id == each.value.vpc_id && s.available_ip_address_count >= 8 && tonumber(split("/", s.cidr_block)[1]) <= 27])
      error_message = "Check subnet VPC, AZs and ALB address capacity."
    }
  }
}

resource "aws_lb_target_group" "api" {
  for_each    = aws_security_group.task
  name        = "grigo-alpha-${each.key}"
  vpc_id      = each.value.vpc_id
  target_type = "ip"
  protocol    = "HTTP"
  port        = 8000
  health_check {
    path    = "/health"
    matcher = "200"
  }
}

resource "aws_lb_listener" "https" {
  for_each          = aws_lb.edge
  load_balancer_arn = each.value.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.edge_network.certificate_arn
  default_action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      status_code  = "404"
    }
  }
}

# Keep forwarding disabled until the distribution-specific origin check is ready.
variable "enable_api_routes" {
  type    = bool
  default = false
}

resource "aws_lb_listener_rule" "api" {
  for_each     = var.enable_api_routes ? aws_lb_target_group.api : {}
  listener_arn = aws_lb_listener.https["alpha"].arn
  priority     = each.key == "control" ? 10 : 20
  action {
    type             = "forward"
    target_group_arn = each.value.arn
  }
  condition {
    host_header {
      values = ["api.grigo.site"]
    }
  }
  condition {
    path_pattern {
      values = local.routes[each.key]
    }
  }
}
