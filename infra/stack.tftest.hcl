# Rules the stack must keep, checked against a mocked provider: no AWS calls, no cost.

variables {
  alarm_email      = "a@example.test"
  services_enabled = false # do not inherit the local run.auto.tfvars
  entra_env        = { ENTRA_TENANT_ID = "t", ENTRA_API_CLIENT_ID = "a", ENTRA_MCP_CLIENT_ID = "m", ENTRA_WEB_CLIENT_ID = "w" }
}

mock_provider "aws" {
  alias = "global"
  mock_resource "aws_wafv2_web_acl" {
    defaults = { arn = "arn:aws:wafv2:us-east-1:111111111111:global/webacl/claimsense/1" }
  }
}

mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-2a", "us-east-2b"] }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "111111111111" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::111111111111:role/claimsense" }
  }
  mock_resource "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::111111111111:oidc-provider/token.actions.githubusercontent.com" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:us-east-2:111111111111:claimsense-alarms" }
  }
  mock_resource "aws_lb" {
    defaults = { arn = "arn:aws:elasticloadbalancing:us-east-2:111111111111:loadbalancer/app/claimsense/1" }
  }
  mock_resource "aws_lb_target_group" {
    defaults = { arn = "arn:aws:elasticloadbalancing:us-east-2:111111111111:targetgroup/claimsense/1" }
  }
  mock_resource "aws_lb_listener" {
    defaults = { arn = "arn:aws:elasticloadbalancing:us-east-2:111111111111:listener/app/claimsense/1/2" }
  }
  mock_resource "aws_service_discovery_http_namespace" {
    defaults = { arn = "arn:aws:servicediscovery:us-east-2:111111111111:namespace/ns-1" }
  }
  mock_resource "aws_ecs_task_definition" {
    defaults = { arn = "arn:aws:ecs:us-east-2:111111111111:task-definition/claimsense:1" }
  }
  mock_resource "aws_db_instance" {
    defaults = { master_user_secret = [{ secret_arn = "arn:aws:secretsmanager:us-east-2:111111111111:secret:rds-master" }] }
  }
}

run "database_is_private" {
  command = apply

  assert {
    condition     = aws_db_instance.this.publicly_accessible == false && aws_db_instance.this.storage_encrypted
    error_message = "the database must be private and encrypted"
  }
  assert {
    condition     = aws_db_instance.this.backup_retention_period == 1 && aws_db_instance.this.instance_class == "db.t4g.micro"
    error_message = "Free plan limits"
  }
  assert {
    condition     = !contains(keys(aws_vpc_security_group_egress_rule.out), "db")
    error_message = "the database needs no outbound rule"
  }
}

run "only_the_listed_paths_are_open" {
  command = apply

  assert {
    condition     = alltrue([for r in aws_vpc_security_group_ingress_rule.internal : r.cidr_ipv4 == null && r.cidr_ipv6 == null])
    error_message = "no internal rule may open to an address range"
  }
  assert {
    condition     = aws_vpc_security_group_ingress_rule.cloudfront_to_alb.cidr_ipv4 == null
    error_message = "the load balancer admits CloudFront's prefix list only"
  }
  assert {
    condition     = toset([for k, v in local.allowed : v.from if v.to == "mcp"]) == toset(["api"])
    error_message = "only the API may reach MCP"
  }
}

run "least_privilege" {
  command = apply

  assert {
    condition     = length(local.tasks.web.secrets) == 0 && length(local.tasks.mcp.secrets) == 1 && length(local.tasks.api.secrets) == 3
    error_message = "each task reads only its own secrets"
  }
  assert {
    condition     = !contains(concat(local.tasks.api.secrets, local.tasks.mcp.secrets), aws_db_instance.this.master_user_secret[0].secret_arn)
    error_message = "only the setup task may read the database admin password"
  }
  assert {
    condition     = toset(flatten([for s in jsondecode(aws_iam_role_policy.mcp_documents.policy).Statement : s.Action])) == toset(["s3:GetObject", "s3:ListBucket"])
    error_message = "MCP reads documents and nothing else"
  }
}

run "services_start_off_and_only_the_api_and_web_are_behind_the_load_balancer" {
  command = apply

  assert {
    condition     = aws_ecs_service.mcp.desired_count == 0 && alltrue([for s in aws_ecs_service.web_facing : s.desired_count == 0])
    error_message = "no task runs until images and data are in place"
  }
  assert {
    condition     = aws_lb.this.internal && length(aws_ecs_service.mcp.load_balancer) == 0
    error_message = "the load balancer is private and MCP is not behind it"
  }
  assert {
    condition     = length(aws_wafv2_web_acl.this) == 1
    error_message = "the rate limit is on by default"
  }
}

run "one_api_task_when_enabled" {
  command = apply
  variables {
    services_enabled = true
    enable_waf       = false
  }

  assert {
    condition     = aws_ecs_service.web_facing["api"].desired_count == 1
    error_message = "exactly one API task (D-025)"
  }
  assert {
    condition     = length(aws_wafv2_web_acl.this) == 0 && aws_cloudfront_distribution.this.web_acl_id == null
    error_message = "the WAF toggle removes the rate limit"
  }
}

run "no_plain_secret_in_any_container" {
  command = apply

  assert {
    condition     = length([for e in flatten([for c in local.containers : c.environment]) : e.name if can(regex("PASSWORD|SECRET|API_KEY|OIDS", e.name))]) == 0
    error_message = "secrets go in `secrets`, not `environment`"
  }
  assert {
    condition     = !contains([for s in local.containers.mcp.secrets : s.name], "OPENAI_API_KEY") && !contains([for s in local.containers.mcp.secrets : s.name], "ENTRA_API_CLIENT_SECRET")
    error_message = "MCP never gets the OpenAI key or the API client secret"
  }
}

run "the_client_secret_cannot_be_passed_as_a_variable" {
  command = plan
  variables {
    entra_env = { ENTRA_TENANT_ID = "t", ENTRA_API_CLIENT_ID = "a", ENTRA_MCP_CLIENT_ID = "m", ENTRA_WEB_CLIENT_ID = "w", ENTRA_API_CLIENT_SECRET = "x" }
  }
  expect_failures = [var.entra_env]
}

run "github_can_only_deploy_and_only_from_main" {
  command = apply

  assert {
    condition     = jsondecode(aws_iam_role.deploy.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:codeninja2022-create@275188180/claimsense-ai@1505580676:ref:refs/heads/main"
    error_message = "the trust rule must name this repository's main branch exactly"
  }
  assert {
    condition     = length([for a in flatten([for s in jsondecode(aws_iam_role_policy.deploy.policy).Statement : s.Action]) : a if can(regex("^(s3|secretsmanager|rds|sts):", a))]) == 0
    error_message = "the deploy role reads no secrets, documents or database"
  }
  assert {
    condition     = length([for s in jsondecode(aws_iam_role_policy.deploy.policy).Statement : s if contains(s.Action, "iam:PassRole") && !contains(s.Resource, "*")]) == 1
    error_message = "PassRole is limited to the task roles"
  }
}

run "every_alarm_emails_someone" {
  command = apply

  assert {
    condition     = length(aws_cloudwatch_metric_alarm.this) == 6 && alltrue([for a in aws_cloudwatch_metric_alarm.this : length(a.alarm_actions) == 1])
    error_message = "six single-metric alarms, each with an action (plus the 5xx one)"
  }
  assert {
    condition     = length(aws_cloudwatch_metric_alarm.errors.alarm_actions) == 1
    error_message = "the 5xx alarm notifies"
  }
}
