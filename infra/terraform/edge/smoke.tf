# Register smoke-only definitions after both images are available. No running tasks.
variable "smoke_digests" {
  type    = map(string)
  default = {}
  validation {
    condition = length(var.smoke_digests) == 0 || (
      sort(keys(var.smoke_digests)) == tolist(["control", "runtime"]) &&
      alltrue([for digest in values(var.smoke_digests) : can(regex("^sha256:[a-f0-9]{64}$", digest))])
    )
    error_message = "Provide both control and runtime image digests or an empty map."
  }
}

resource "aws_iam_role" "pull" {
  for_each = var.smoke_digests
  name     = "grigo-alpha-${each.key}-execution"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = var.account_id }
        ArnLike      = { "aws:SourceArn" = "arn:aws:ecs:ap-northeast-2:${var.account_id}:*" }
      }
    }]
  })
}

resource "aws_iam_role_policy" "pull" {
  for_each = aws_iam_role.pull
  role     = each.value.id
  name     = "image-and-logs"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"]
        Resource = aws_ecr_repository.api[each.key].arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.api[each.key].arn}:log-stream:*"
      }
    ]
  })
}

resource "aws_ecs_task_definition" "smoke" {
  for_each                 = var.smoke_digests
  family                   = "grigo-alpha-${each.key}-smoke"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.pull[each.key].arn
  depends_on               = [aws_iam_role_policy.pull]
  container_definitions = jsonencode([{
    name         = each.key
    image        = "${aws_ecr_repository.api[each.key].repository_url}@${each.value}"
    essential    = true
    portMappings = [{ containerPort = 8000, protocol = "tcp" }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.api[each.key].name
        awslogs-region        = "ap-northeast-2"
        awslogs-stream-prefix = "smoke"
      }
    }
  }])
}
