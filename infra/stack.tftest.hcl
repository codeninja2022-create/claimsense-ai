# Rules the stack must keep, checked against a mocked provider: no AWS calls, no cost.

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
