variable "enable_postgres" {
  type    = bool
  default = false
}

data "aws_subnet" "app" {
  id = data.aws_instance.alpha.subnet_id
}

data "aws_subnets" "alpha" {
  filter {
    name   = "vpc-id"
    values = [data.aws_subnet.app.vpc_id]
  }
}

resource "aws_db_subnet_group" "alpha" {
  count      = var.enable_postgres ? 1 : 0
  name       = var.postgres.subnet_group_name
  subnet_ids = data.aws_subnets.alpha.ids
}

resource "aws_security_group" "postgres" {
  count  = var.enable_postgres ? 1 : 0
  name   = var.postgres.security_group_name
  vpc_id = data.aws_subnet.app.vpc_id
  ingress {
    protocol        = "tcp"
    from_port       = 5432
    to_port         = 5432
    security_groups = [var.app_security_group_id]
  }
}

resource "aws_db_instance" "alpha" {
  count                       = var.enable_postgres ? 1 : 0
  identifier                  = var.postgres.identifier
  engine                      = "postgres"
  engine_version              = "17"
  instance_class              = "db.t4g.micro"
  allocated_storage           = 20
  storage_type                = "gp3"
  storage_encrypted           = true
  publicly_accessible         = false
  db_subnet_group_name        = aws_db_subnet_group.alpha[0].name
  vpc_security_group_ids      = [aws_security_group.postgres[0].id]
  username                    = var.postgres.username
  manage_master_user_password = true
  backup_retention_period     = 7
  deletion_protection         = true
  skip_final_snapshot         = false
  final_snapshot_identifier   = var.postgres.final_snapshot_identifier
  auto_minor_version_upgrade  = true
  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = contains(data.aws_instance.alpha.vpc_security_group_ids, var.app_security_group_id)
      error_message = "Verify the application security group before provisioning."
    }
  }
}

