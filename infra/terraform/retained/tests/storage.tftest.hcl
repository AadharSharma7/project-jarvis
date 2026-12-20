mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
}

run "retained_recordings_and_identity" {
  command = plan
  assert {
    condition     = !aws_s3_bucket.recordings.force_destroy && aws_s3_bucket_public_access_block.recordings.block_public_policy && aws_s3_bucket_public_access_block.recordings.ignore_public_acls
    error_message = "The retained recordings bucket must stay private and cannot be force-emptied."
  }
  assert {
    condition     = one(aws_s3_bucket_lifecycle_configuration.recordings.rule).expiration[0].days == 30 && one(aws_s3_bucket_lifecycle_configuration.recordings.rule).filter[0].prefix == "recordings/"
    error_message = "Retained audio must expire after 30 days under recordings/."
  }
  assert {
    condition     = aws_cognito_user_pool.jarvis.admin_create_user_config[0].allow_admin_create_user_only
    error_message = "Only an administrator may provision Jarvis users."
  }
}
