# GitHub Actions deploys with short-lived tokens (OIDC): no AWS keys are stored in GitHub.
# The deploy role can ship images and restart services. It cannot read secrets, documents or the database directly.
# It CAN register a setup task that uses the setup role, so whoever can push to main can reach those secrets.

variable "github_subject" {
  type = string
  # This repository uses GitHub's immutable subject claim (owner and repo ids included). Check with:
  #   gh api repos/<owner>/<repo>/actions/oidc/customization/sub
  default = "repo:codeninja2022-create@275188180/claimsense-ai@1505580676:ref:refs/heads/main"
}

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

resource "aws_iam_role" "deploy" {
  name = "${local.name}-github-deploy"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
      Condition = { StringEquals = {
        "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
        "token.actions.githubusercontent.com:sub" = var.github_subject
      } }
    }]
  })
}

locals {
  ecs_arn = "arn:aws:ecs:${var.region}:${data.aws_caller_identity.current.account_id}"
}

resource "aws_iam_role_policy" "deploy" {
  name = "ship-images-and-restart-services"
  role = aws_iam_role.deploy.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = ["*"] },
      {
        Effect = "Allow"
        Action = ["ecr:DescribeRepositories", "ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer",
        "ecr:BatchGetImage", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart", "ecr:CompleteLayerUpload", "ecr:PutImage"]
        Resource = [for r in aws_ecr_repository.this : r.arn]
      },
      # Neither action supports a resource restriction.
      { Effect = "Allow", Action = ["ecs:RegisterTaskDefinition", "ecs:DescribeTaskDefinition"], Resource = ["*"] },
      { Effect = "Allow", Action = ["ecs:UpdateService", "ecs:DescribeServices"], Resource = ["${local.ecs_arn}:service/${local.name}/*"] },
      {
        Effect    = "Allow"
        Action    = ["ecs:RunTask"]
        Resource  = ["${local.ecs_arn}:task-definition/${local.name}-setup:*"]
        Condition = { ArnEquals = { "ecs:cluster" = "${local.ecs_arn}:cluster/${local.name}" } }
      },
      { Effect = "Allow", Action = ["ecs:DescribeTasks"], Resource = ["${local.ecs_arn}:task/${local.name}/*"] },
      {
        Effect    = "Allow"
        Action    = ["iam:PassRole"]
        Resource  = concat([for r in aws_iam_role.execution : r.arn], [aws_iam_role.mcp_task.arn])
        Condition = { StringEquals = { "iam:PassedToService" = "ecs-tasks.amazonaws.com" } }
      },
      { Effect = "Allow", Action = ["logs:GetLogEvents"], Resource = ["${aws_cloudwatch_log_group.this["setup"].arn}:*"] },
    ]
  })
}

output "deploy_role_arn" {
  value = aws_iam_role.deploy.arn
}
