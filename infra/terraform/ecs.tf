resource "aws_ecs_cluster" "jarvis" {
  name = local.name
}

resource "aws_cloudwatch_log_group" "jarvis" {
  name              = "/ecs/${local.name}"
  retention_in_days = 7
}

locals {
  db_env = {
    JARVIS_DB_HOST    = aws_db_instance.jarvis.address
    JARVIS_DB_CA_FILE = "/opt/jarvis/us-west-2-bundle.pem"
  }
  db_secrets = {
    JARVIS_DB_USER     = "${local.db_secret_arn}:username::"
    JARVIS_DB_PASSWORD = "${local.db_secret_arn}:password::"
  }
  app_env = {
    JARVIS_PUBLIC_ORIGIN     = local.origin
    JARVIS_ALB_ARN           = aws_lb.jarvis.arn
    JARVIS_COGNITO_ISSUER    = "https://cognito-idp.${local.region}.amazonaws.com/${local.retained.pool_id}"
    JARVIS_COGNITO_DOMAIN    = "${local.retained.login_domain}.auth.${local.region}.amazoncognito.com"
    JARVIS_COGNITO_CLIENT_ID = aws_cognito_user_pool_client.alb.id
    JARVIS_OWNER_SUB         = var.owner_sub
    JARVIS_RECORDINGS_BUCKET = local.retained.bucket
    RECORDING_DAYS           = "30"
  }
  tasks = {
    app = {
      command     = ["uvicorn", "jarvis.app:app", "--host", "0.0.0.0", "--port", "8000", "--ws-max-size", "1600000"]
      environment = merge(local.db_env, local.app_env)
      secrets     = merge(local.db_secrets, { OPENAI_API_KEY = local.retained.openai_secret_arn })
    }
    migrate = {
      command     = ["python", "-m", "jarvis.migrate"]
      environment = local.db_env
      secrets     = local.db_secrets
    }
  }
  task_network = {
    awsvpcConfiguration = {
      assignPublicIp = "ENABLED"
      subnets        = values(aws_subnet.public)[*].id
      securityGroups = [aws_security_group.task.id]
    }
  }
}
resource "aws_ecs_task_definition" "jarvis" {
  for_each                 = local.tasks
  family                   = "${local.name}-${each.key}"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.execution[each.key].arn
  task_role_arn            = each.key == "app" ? aws_iam_role.app.arn : null
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name         = each.key, image = local.image, essential = true
    entryPoint   = ["python", "/opt/jarvis/launch.py"]
    command      = each.value.command
    environment  = [for k, v in each.value.environment : { name = k, value = v }]
    secrets      = [for k, v in each.value.secrets : { name = k, valueFrom = v }]
    portMappings = each.key == "app" ? [{ containerPort = 8000, protocol = "tcp" }] : []
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-region        = local.region
        awslogs-group         = aws_cloudwatch_log_group.jarvis.name
        awslogs-stream-prefix = each.key
      }
    }
  }])
}

resource "terraform_data" "migrate" {
  triggers_replace = [aws_ecs_task_definition.jarvis["migrate"].arn, aws_db_instance.jarvis.resource_id, terraform_data.run.id]
  provisioner "local-exec" {
    command = "sh \"${path.module}/scripts/migrate.sh\""
    environment = {
      AWS_REGION      = local.region
      CLUSTER         = aws_ecs_cluster.jarvis.arn
      TASK_DEFINITION = aws_ecs_task_definition.jarvis["migrate"].arn
      TASK_NETWORK    = jsonencode(local.task_network)
    }
  }
  depends_on = [aws_route_table_association.public, aws_iam_role_policy.inject,
    aws_iam_role_policy_attachment.execution, aws_vpc_security_group_egress_rule.task_https,
  aws_vpc_security_group_egress_rule.task_db, aws_vpc_security_group_ingress_rule.db]
}

resource "aws_ecs_service" "app" {
  name                              = local.name
  cluster                           = aws_ecs_cluster.jarvis.id
  task_definition                   = aws_ecs_task_definition.jarvis["app"].arn
  launch_type                       = "FARGATE"
  desired_count                     = 1
  platform_version                  = "1.4.0"
  wait_for_steady_state             = true
  health_check_grace_period_seconds = 60
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets          = values(aws_subnet.public)[*].id
    security_groups  = [aws_security_group.task.id]
    assign_public_ip = true
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.app.arn
    container_name   = "app"
    container_port   = 8000
  }
  depends_on = [terraform_data.migrate, aws_lb_listener.https, aws_iam_role_policy.recordings,
  aws_vpc_security_group_ingress_rule.task, aws_vpc_security_group_egress_rule.alb_task]
}

output "console_url" {
  value = local.origin
}
