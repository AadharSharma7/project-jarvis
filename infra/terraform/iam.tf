locals {
  ecs_trust = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole"
      Condition = { StringEquals = { "aws:SourceAccount" = local.retained.account_id } }
    }]
  })
  db_secret_arn = aws_db_instance.jarvis.master_user_secret[0].secret_arn
}

resource "aws_iam_role" "execution" {
  for_each           = toset(["app", "migrate"])
  name               = "${local.name}-${each.key}-execution"
  assume_role_policy = local.ecs_trust
}
resource "aws_iam_role_policy_attachment" "execution" {
  for_each   = aws_iam_role.execution
  role       = each.value.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}
resource "aws_iam_role_policy" "inject" {
  for_each = aws_iam_role.execution
  name     = "inject-secrets"
  role     = each.value.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow", Action = "secretsmanager:GetSecretValue"
      Resource = each.key == "app" ? [local.db_secret_arn, local.retained.openai_secret_arn] : [local.db_secret_arn]
    }]
  })
}
resource "aws_iam_role" "app" {
  name               = "${local.name}-app"
  assume_role_policy = local.ecs_trust
}
resource "aws_iam_role_policy" "recordings" {
  name = "jarvis-recordings"
  role = aws_iam_role.app.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion"], Resource = "${local.retained.bucket_arn}/recordings/*" },
      { Effect = "Allow", Action = "s3:ListBucketVersions", Resource = local.retained.bucket_arn,
      Condition = { StringLike = { "s3:prefix" = "recordings/*" } } }
    ]
  })
}
