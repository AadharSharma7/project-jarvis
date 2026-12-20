resource "aws_db_subnet_group" "db" {
  name       = local.name
  subnet_ids = values(aws_subnet.database)[*].id
}

resource "aws_db_instance" "jarvis" {
  identifier                  = local.name
  engine                      = "postgres"
  engine_version              = "16"
  instance_class              = "db.t4g.micro"
  allocated_storage           = 20
  storage_type                = "gp3"
  storage_encrypted           = true
  multi_az                    = false
  publicly_accessible         = false
  db_subnet_group_name        = aws_db_subnet_group.db.name
  vpc_security_group_ids      = [aws_security_group.db.id]
  db_name                     = var.restore_snapshot_identifier == null ? "jarvis" : null
  username                    = var.restore_snapshot_identifier == null ? "jarvis" : null
  manage_master_user_password = true
  snapshot_identifier         = var.restore_snapshot_identifier
  backup_retention_period     = 1
  skip_final_snapshot         = false
  final_snapshot_identifier   = "${local.name}-final-${terraform_data.run.id}"
  copy_tags_to_snapshot       = true
}

output "final_snapshot_identifier" {
  description = "Record this before destroying the temporary state; RDS creates it at deletion."
  value       = aws_db_instance.jarvis.final_snapshot_identifier
}
