resource "aws_acm_certificate" "jarvis" {
  domain_name       = var.domain
  validation_method = "DNS"
  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_route53_record" "validation" {
  zone_id = var.zone_id
  name    = one(aws_acm_certificate.jarvis.domain_validation_options).resource_record_name
  type    = one(aws_acm_certificate.jarvis.domain_validation_options).resource_record_type
  ttl     = 60
  records = [one(aws_acm_certificate.jarvis.domain_validation_options).resource_record_value]
}
resource "aws_acm_certificate_validation" "jarvis" {
  certificate_arn         = aws_acm_certificate.jarvis.arn
  validation_record_fqdns = [aws_route53_record.validation.fqdn]
}

resource "aws_cognito_user_pool_client" "alb" {
  name                                 = "${local.name}-alb"
  user_pool_id                         = local.retained.pool_id
  generate_secret                      = true
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email"]
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = ["${local.origin}/oauth2/idpresponse"]
  logout_urls                          = ["${local.origin}/signed-out"]
}

resource "aws_lb" "jarvis" {
  name                 = local.name
  internal             = false
  load_balancer_type   = "application"
  security_groups      = [aws_security_group.alb.id]
  subnets              = values(aws_subnet.public)[*].id
  idle_timeout         = 300
  preserve_host_header = true
  depends_on           = [aws_route_table_association.public]
}
resource "aws_lb_target_group" "app" {
  name                 = local.name
  port                 = 8000
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.jarvis.id
  deregistration_delay = 30
  health_check {
    path    = "/healthz"
    matcher = "200"
  }
}
resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.jarvis.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = aws_acm_certificate_validation.jarvis.certificate_arn
  default_action {
    order = 1
    type  = "authenticate-cognito"
    authenticate_cognito {
      user_pool_arn              = local.retained.pool_arn
      user_pool_client_id        = aws_cognito_user_pool_client.alb.id
      user_pool_domain           = local.retained.login_domain
      scope                      = "openid email"
      on_unauthenticated_request = "authenticate"
      session_timeout            = 3600
    }
  }
  default_action {
    order            = 2
    type             = "forward"
    target_group_arn = aws_lb_target_group.app.arn
  }
}
resource "aws_lb_listener_rule" "signed_out" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 10
  condition {
    path_pattern { values = ["/signed-out"] }
  }
  action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      message_body = "Signed out of Jarvis."
      status_code  = "200"
    }
  }
}
resource "aws_route53_record" "console" {
  zone_id = var.zone_id
  name    = var.domain
  type    = "A"
  alias {
    name                   = aws_lb.jarvis.dns_name
    zone_id                = aws_lb.jarvis.zone_id
    evaluate_target_health = true
  }
}
