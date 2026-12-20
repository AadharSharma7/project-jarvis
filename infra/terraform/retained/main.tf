data "aws_caller_identity" "current" {}

locals {
  prefix = "jarvis-pilot"
}

resource "aws_s3_bucket" "recordings" {
  bucket        = "${local.prefix}-recordings-${data.aws_caller_identity.current.account_id}-us-west-2"
  force_destroy = false
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_public_access_block" "recordings" {
  bucket                  = aws_s3_bucket.recordings.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "recordings" {
  bucket = aws_s3_bucket.recordings.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# This dedicated bucket is unversioned. Expiration permanently removes the WAV.
resource "aws_s3_bucket_lifecycle_configuration" "recordings" {
  bucket = aws_s3_bucket.recordings.id
  rule {
    id     = "expire-recordings"
    status = "Enabled"
    filter {
      prefix = "recordings/"
    }
    expiration {
      days = 30
    }
  }
}

resource "aws_ecr_repository" "app" {
  name                 = local.prefix
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false
  lifecycle {
    prevent_destroy = true
  }
}

# Only the secret container is managed here. Set its value outside Terraform.
resource "aws_secretsmanager_secret" "openai" {
  name = "${local.prefix}/openai"
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_cognito_user_pool" "jarvis" {
  name                     = local.prefix
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]
  admin_create_user_config {
    allow_admin_create_user_only = true
  }
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_cognito_user_pool_domain" "jarvis" {
  domain       = "${local.prefix}-${data.aws_caller_identity.current.account_id}"
  user_pool_id = aws_cognito_user_pool.jarvis.id
}

output "jarvis" {
  value = {
    account_id        = data.aws_caller_identity.current.account_id
    bucket            = aws_s3_bucket.recordings.id
    bucket_arn        = aws_s3_bucket.recordings.arn
    repository_url    = aws_ecr_repository.app.repository_url
    openai_secret_arn = aws_secretsmanager_secret.openai.arn
    pool_id           = aws_cognito_user_pool.jarvis.id
    pool_arn          = aws_cognito_user_pool.jarvis.arn
    login_domain      = aws_cognito_user_pool_domain.jarvis.domain
  }
}
