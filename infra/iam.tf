# Secrets (empty shells: scripts/put_secrets.py sets the values), log groups, and one role per task.

resource "aws_secretsmanager_secret" "this" {
  for_each                = toset(["openai-api-key", "entra-client-secret", "app-db-password", "mcp-db-password", "entra-oids"])
  name                    = "${local.name}/${each.key}"
  recovery_window_in_days = 0 # teardown frees the name at once
}

resource "aws_cloudwatch_log_group" "this" {
  for_each          = toset(["api", "mcp", "web", "setup"])
  name              = "/${local.name}/${each.key}"
  retention_in_days = 7
}

locals {
  secret = { for k, s in aws_secretsmanager_secret.this : k => s.arn }

  # What ECS needs to START each task: its image, its log group, and only the secrets it is given.
  tasks = {
    api   = { repo = "api", secrets = [local.secret["openai-api-key"], local.secret["entra-client-secret"], local.secret["app-db-password"]] }
    mcp   = { repo = "api", secrets = [local.secret["mcp-db-password"]] }
    web   = { repo = "web", secrets = [] }
    setup = { repo = "setup", secrets = [aws_db_instance.this.master_user_secret[0].secret_arn, local.secret["app-db-password"], local.secret["mcp-db-password"], local.secret["entra-oids"]] }
  }
}

data "aws_iam_policy_document" "ecs_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_iam_role" "execution" {
  for_each           = local.tasks
  name               = "${local.name}-${each.key}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_trust.json
}

resource "aws_iam_role_policy" "execution" {
  for_each = local.tasks
  name     = "start-own-task"
  role     = aws_iam_role.execution[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = ["*"] }, # has no resource level
      {
        Effect   = "Allow"
        Action   = ["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"]
        Resource = [aws_ecr_repository.this[each.value.repo].arn]
      },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = ["${aws_cloudwatch_log_group.this[each.key].arn}:*"] },
      ], length(each.value.secrets) == 0 ? [] : [
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = each.value.secrets },
    ])
  })
}

# What the running CODE may do in AWS. Only MCP gets anything; the other tasks have no task role at all.
resource "aws_iam_role" "mcp_task" {
  name               = "${local.name}-mcp-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_trust.json
}

resource "aws_iam_role_policy" "mcp_documents" {
  name = "read-documents"
  role = aws_iam_role.mcp_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject"], Resource = ["${aws_s3_bucket.documents.arn}/documents/claims/*"] },
      # So a missing object answers NoSuchKey, not AccessDenied. No s3:prefix condition: a GetObject carries no
      # prefix, so a condition would never match and every missing file would look like "access denied".
      { Effect = "Allow", Action = ["s3:ListBucket"], Resource = [aws_s3_bucket.documents.arn] },
    ]
  })
}
