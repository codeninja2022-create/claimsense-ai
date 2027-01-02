# Alarms by email, a budget alert and one dashboard. Metrics only: MCP logs harmless tracebacks, so no log-text alarms.

variable "alarm_email" {
  type        = string
  description = "Gets alarm and budget mail. Set in the gitignored infra/monitoring.auto.tfvars."
}

resource "aws_sns_topic" "alarms" {
  name = "${local.name}-alarms"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email # must be confirmed by clicking the link AWS sends
}

locals {
  alb = aws_lb.this.arn_suffix
  tg  = { for k, g in aws_lb_target_group.this : k => g.arn_suffix }

  alarms = merge(
    { for k in ["api", "web"] : "unhealthy-${k}" => {
      namespace = "AWS/ApplicationELB", metric = "UnHealthyHostCount", stat = "Maximum", period = 60, periods = 2,
      above     = true, threshold = 0, dimensions = { LoadBalancer = local.alb, TargetGroup = local.tg[k] }
    } },
    { for k in ["api", "mcp"] : "cpu-${k}" => {
      namespace = "AWS/ECS", metric = "CPUUtilization", stat = "Average", period = 300, periods = 3,
      above     = true, threshold = 80, dimensions = { ClusterName = aws_ecs_cluster.this.name, ServiceName = k }
    } },
    { "db-storage" = {
      namespace = "AWS/RDS", metric = "FreeStorageSpace", stat = "Minimum", period = 300, periods = 1,
      above     = false, threshold = 2 * 1024 * 1024 * 1024, dimensions = { DBInstanceIdentifier = aws_db_instance.this.identifier }
    } },
    { "slow-responses" = {
      namespace = "AWS/ApplicationELB", metric = "TargetResponseTime", stat = "p95", period = 300, periods = 3,
      above     = true, threshold = 1, dimensions = { LoadBalancer = local.alb, TargetGroup = local.tg["api"] }
    } },
  )
}

resource "aws_cloudwatch_metric_alarm" "this" {
  for_each            = local.alarms
  alarm_name          = "${local.name}-${each.key}"
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = each.value.dimensions
  statistic           = startswith(each.value.stat, "p") ? null : each.value.stat
  extended_statistic  = startswith(each.value.stat, "p") ? each.value.stat : null
  period              = each.value.period
  evaluation_periods  = each.value.periods
  threshold           = each.value.threshold
  comparison_operator = each.value.above ? "GreaterThanThreshold" : "LessThanThreshold"
  treat_missing_data  = "notBreaching" # a stopped stack is not an incident
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

# 5xx from the app and from the load balancer itself (no healthy target shows up only in the second).
resource "aws_cloudwatch_metric_alarm" "errors" {
  alarm_name          = "${local.name}-5xx"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  threshold           = 5
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]

  metric_query {
    id          = "total"
    expression  = "FILL(app, 0) + FILL(lb, 0)"
    return_data = true
  }
  dynamic "metric_query" {
    for_each = { app = "HTTPCode_Target_5XX_Count", lb = "HTTPCode_ELB_5XX_Count" }
    content {
      id = metric_query.key
      metric {
        namespace   = "AWS/ApplicationELB"
        metric_name = metric_query.value
        dimensions  = { LoadBalancer = local.alb }
        stat        = "Sum"
        period      = 300
      }
    }
  }
}

resource "aws_budgets_budget" "monthly" {
  name         = "${local.name}-monthly"
  budget_type  = "COST"
  limit_amount = "50"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  # Credits hide the spend otherwise: the alert must fire on usage, not on what reaches a card.
  cost_types {
    include_credit = false
  }

  dynamic "notification" {
    for_each = [50, 80]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.alarm_email]
    }
  }
}

resource "aws_cloudwatch_dashboard" "this" {
  dashboard_name = local.name
  dashboard_body = jsonencode({
    widgets = [for i, w in [
      { title = "Error rate (%)", metrics = [
        [{ expression = "100 * (FILL(e, 0) + FILL(l, 0)) / calls", label = "5xx %", id = "rate" }],
        ["AWS/ApplicationELB", "HTTPCode_Target_5XX_Count", "LoadBalancer", local.alb, { id = "e", stat = "Sum", visible = false }],
        [".", "HTTPCode_ELB_5XX_Count", ".", ".", { id = "l", stat = "Sum", visible = false }],
        [".", "RequestCount", ".", ".", { id = "calls", stat = "Sum", visible = false }],
      ] },
      { title = "Call volume (requests per minute)", metrics = [
        ["AWS/ApplicationELB", "RequestCount", "LoadBalancer", local.alb, { stat = "Sum" }],
      ] },
      { title = "API latency (seconds)", metrics = [
        ["AWS/ApplicationELB", "TargetResponseTime", "LoadBalancer", local.alb, "TargetGroup", local.tg["api"], { stat = "p95", label = "p95" }],
        ["...", { stat = "p50", label = "median" }],
      ] },
      { title = "CPU (%)", metrics = [
        for s in ["api", "mcp", "web"] : ["AWS/ECS", "CPUUtilization", "ClusterName", aws_ecs_cluster.this.name, "ServiceName", s]
      ] },
      ] : {
      type       = "metric", x = (i % 2) * 12, y = floor(i / 2) * 6, width = 12, height = 6
      properties = { title = w.title, region = var.region, view = "timeSeries", period = 60, metrics = w.metrics }
    }]
  })
}
