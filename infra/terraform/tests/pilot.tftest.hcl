mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
}

override_data {
  target = data.terraform_remote_state.retained
  values = {
    outputs = {
      jarvis = {
        account_id        = "123456789012"
        bucket            = "test-recordings"
        bucket_arn        = "arn:aws:s3:::test-recordings"
        repository_url    = "123456789012.dkr.ecr.us-west-2.amazonaws.com/jarvis-pilot"
        openai_secret_arn = "arn:aws:secretsmanager:us-west-2:123456789012:secret:jarvis/openai-123456"
        pool_id           = "us-west-2_Example"
        pool_arn          = "arn:aws:cognito-idp:us-west-2:123456789012:userpool/us-west-2_Example"
        login_domain      = "jarvis-test"
      }
    }
  }
}
override_resource {
  target          = terraform_data.run
  override_during = plan
  values          = { id = "ee46d28f-c371-471f-9543-e75fa6743ab8" }
}
variables {
  zone_id      = "ZTESTZONE123456"
  owner_sub    = "abcd1234-aaaa-4aaa-8aaa-123456789012"
  image_digest = "sha256:0000000000000000000000000000000000000000000000000000000000000000"
}

run "temporary_environment" {
  command = plan

  assert {
    condition     = aws_db_instance.jarvis.skip_final_snapshot == false && aws_db_instance.jarvis.final_snapshot_identifier == "jarvis-pilot-final-ee46d28f-c371-471f-9543-e75fa6743ab8" && aws_db_instance.jarvis.storage_encrypted && !aws_db_instance.jarvis.publicly_accessible
    error_message = "Teardown must request a named final snapshot of the private encrypted database."
  }
  assert {
    condition     = length(aws_subnet.database) == 2 && aws_ecs_service.app.desired_count == 1 && aws_lb_target_group.app.health_check[0].path == "/healthz"
    error_message = "Expected one web task, a DB subnet pair, and the Jarvis health probe."
  }
  assert {
    condition     = local.tasks.app.environment.JARVIS_RECORDINGS_BUCKET == "test-recordings" && local.tasks.app.environment.RECORDING_DAYS == "30" && local.tasks.app.environment.JARVIS_OWNER_SUB == var.owner_sub && local.tasks.app.environment.JARVIS_DB_CA_FILE == local.tasks.migrate.environment.JARVIS_DB_CA_FILE
    error_message = "Hosted tasks must use the retained bucket, owner identity, and verified database TLS."
  }
  assert {
    condition     = contains(keys(local.tasks.app.secrets), "OPENAI_API_KEY") && !contains(keys(local.tasks.migrate.secrets), "OPENAI_API_KEY") && local.tasks.migrate.command[2] == "jarvis.migrate"
    error_message = "The migration task must use the release command and only its database credentials."
  }
  assert {
    condition     = anytrue([for action in aws_lb_listener.https.default_action : action.type == "authenticate-cognito" && action.order == 1]) && aws_cognito_user_pool_client.alb.callback_urls == toset(["https://jarvis.example.com/oauth2/idpresponse"])
    error_message = "Requests must authenticate before forwarding to Jarvis."
  }
}
run "restore_previous_test" {
  command = plan
  variables {
    restore_snapshot_identifier = "jarvis-pilot-final-prior"
  }
  assert {
    condition     = aws_db_instance.jarvis.snapshot_identifier == "jarvis-pilot-final-prior" && !aws_db_instance.jarvis.skip_final_snapshot && aws_db_instance.jarvis.manage_master_user_password
    error_message = "Restore must use the selected snapshot and retain the next run's data."
  }
}
