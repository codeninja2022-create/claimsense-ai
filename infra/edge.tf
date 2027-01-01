# CloudFront (public HTTPS) -> VPC origin -> internal load balancer -> API or web. Optional WAF rate limit.

variable "enable_waf" {
  type        = bool
  default     = true # on while the link is shared (demo, grading); about $6 a month
  description = "Rate limit per source IP at CloudFront"
}

variable "waf_limit_per_5_minutes" {
  type    = number
  default = 2000
}

# A CloudFront web ACL can only be created in us-east-1.
provider "aws" {
  alias   = "global"
  region  = "us-east-1"
  profile = var.profile
  default_tags {
    tags = { project = local.name }
  }
}

resource "aws_lb" "this" {
  name               = local.name
  internal           = true
  load_balancer_type = "application"
  security_groups    = [aws_security_group.this["alb"].id]
  subnets            = aws_subnet.private[*].id
}

resource "aws_lb_target_group" "this" {
  for_each             = { api = { port = 8000, path = "/healthz" }, web = { port = 80, path = "/" } }
  name                 = "${local.name}-${each.key}"
  port                 = each.value.port
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.this.id
  deregistration_delay = 30
  health_check {
    path                = each.value.path
    interval            = 15
    healthy_threshold   = 2
    unhealthy_threshold = 3
    matcher             = "200"
  }
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.this.arn
  port              = 80
  protocol          = "HTTP"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this["web"].arn
  }
}

locals {
  api_paths = jsondecode(file("${path.module}/api_paths.json"))
}

resource "aws_lb_listener_rule" "api" {
  count        = ceil(length(local.api_paths) / 5) # a condition holds at most 5 patterns
  listener_arn = aws_lb_listener.http.arn
  priority     = 10 + count.index
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this["api"].arn
  }
  condition {
    path_pattern {
      values = slice(local.api_paths, count.index * 5, min((count.index + 1) * 5, length(local.api_paths)))
    }
  }
}

resource "aws_wafv2_web_acl" "this" {
  count    = var.enable_waf ? 1 : 0
  provider = aws.global
  name     = local.name
  scope    = "CLOUDFRONT"

  default_action {
    allow {}
  }

  rule {
    name     = "rate-limit-per-ip"
    priority = 1
    action {
      block {}
    }
    statement {
      rate_based_statement {
        limit              = var.waf_limit_per_5_minutes
        aggregate_key_type = "IP"
      }
    }
    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "${local.name}-rate"
      sampled_requests_enabled   = true
    }
  }

  visibility_config {
    cloudwatch_metrics_enabled = true
    metric_name                = local.name
    sampled_requests_enabled   = true
  }
}

resource "aws_cloudfront_vpc_origin" "alb" {
  vpc_origin_endpoint_config {
    name                   = local.name
    arn                    = aws_lb.this.arn
    http_port              = 80
    https_port             = 443
    origin_protocol_policy = "http-only"
    origin_ssl_protocols {
      items    = ["TLSv1.2"]
      quantity = 1
    }
  }
  depends_on = [aws_internet_gateway.this, aws_lb_listener.http]
}

data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled"
}

data "aws_cloudfront_origin_request_policy" "all_but_host" {
  name = "Managed-AllViewerExceptHostHeader" # forwards Authorization and Idempotency-Key
}

resource "aws_cloudfront_distribution" "this" {
  enabled    = true
  comment    = local.name
  web_acl_id = var.enable_waf ? aws_wafv2_web_acl.this[0].arn : null

  origin {
    origin_id   = "alb"
    domain_name = aws_lb.this.dns_name
    vpc_origin_config {
      vpc_origin_id = aws_cloudfront_vpc_origin.alb.id
    }
  }

  default_cache_behavior {
    target_origin_id         = "alb"
    viewer_protocol_policy   = "redirect-to-https"
    allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods           = ["GET", "HEAD"]
    cache_policy_id          = data.aws_cloudfront_cache_policy.disabled.id
    origin_request_policy_id = data.aws_cloudfront_origin_request_policy.all_but_host.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }
}

output "url" {
  value = "https://${aws_cloudfront_distribution.this.domain_name}"
}
output "alb_dns" {
  value = aws_lb.this.dns_name
}
output "cluster" {
  value = aws_ecs_cluster.this.name
}
