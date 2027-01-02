# ECS services: API (one task, D-025), MCP (reachable only by the API, through Service Connect), web, and the
# one-off setup task definition.

resource "aws_ecs_cluster" "this" {
  name = local.name
}

resource "aws_service_discovery_http_namespace" "this" {
  name = local.name
}

locals {
  db_url = "@${aws_db_instance.this.address}:5432/claimsense?sslmode=require" # no password: PGPASSWORD is a secret
  images = { for k, r in aws_ecr_repository.this : k => "${r.repository_url}:${var.image_tag}" }
  entra  = [for k, v in var.entra_env : { name = k, value = v }]

  logs = { for k, g in aws_cloudwatch_log_group.this : k => {
    logDriver = "awslogs"
    options   = { "awslogs-group" = g.name, "awslogs-region" = var.region, "awslogs-stream-prefix" = k }
  } }

  containers = {
    api = {
      image        = local.images["api"]
      portMappings = [{ name = "api", containerPort = 8000, protocol = "tcp" }]
      stopTimeout  = 120 # let a running draft finish on a deploy
      environment = concat(local.entra, [
        { name = "APP_ENV", value = "prod" },
        { name = "DATABASE_URL", value = "postgresql://claimsense_app${local.db_url}" },
        { name = "MCP_URL", value = "http://mcp:8100/mcp" },
        { name = "RECOMMENDATION_MODE", value = var.recommendation_mode },
        { name = "MOCK_RUN_DELAY_SECONDS", value = tostring(var.mock_run_delay_seconds) },
        { name = "MAX_CONCURRENT_RUNS", value = "4" },
      ])
      secrets = [
        { name = "PGPASSWORD", valueFrom = local.secret["app-db-password"] },
        { name = "ENTRA_API_CLIENT_SECRET", valueFrom = local.secret["entra-client-secret"] },
        { name = "OPENAI_API_KEY", valueFrom = local.secret["openai-api-key"] },
      ]
    }
    mcp = {
      image        = local.images["api"]
      command      = ["python", "-m", "mcp_server"]
      portMappings = [{ name = "mcp", containerPort = 8100, protocol = "tcp" }]
      environment = concat(local.entra, [
        { name = "APP_ENV", value = "prod" },
        { name = "MCP_HOST", value = "0.0.0.0" },
        { name = "MCP_DATABASE_URL", value = "postgresql://claimsense_mcp${local.db_url}" },
        { name = "DOCUMENT_BUCKET", value = aws_s3_bucket.documents.bucket },
        { name = "EMBEDDING_PROVIDER", value = "fake" }, # as evaluated; MCP gets no OpenAI key
      ])
      secrets = [{ name = "PGPASSWORD", valueFrom = local.secret["mcp-db-password"] }]
      healthCheck = {
        command     = ["CMD", "python", "-c", "import socket; socket.create_connection(('127.0.0.1', 8100), 2)"]
        interval    = 15
        timeout     = 5
        retries     = 3
        startPeriod = 20
      }
    }
    web = {
      image        = local.images["web"]
      portMappings = [{ name = "web", containerPort = 80, protocol = "tcp" }]
      environment  = []
      secrets      = []
    }
    setup = {
      image = local.images["setup"]
      environment = [
        { name = "DATABASE_URL", value = "postgresql://claimsense${local.db_url}" },
        { name = "EMBEDDING_PROVIDER", value = "fake" },
      ]
      secrets = [
        { name = "PGPASSWORD", valueFrom = "${aws_db_instance.this.master_user_secret[0].secret_arn}:password::" },
        { name = "APP_DB_PASSWORD", valueFrom = local.secret["app-db-password"] },
        { name = "MCP_DB_PASSWORD", valueFrom = local.secret["mcp-db-password"] },
        { name = "ENTRA_OIDS_CSV", valueFrom = local.secret["entra-oids"] },
      ]
    }
  }

  sizes = { api = [512, 1024], mcp = [512, 1024], web = [256, 512], setup = [256, 512] }
}

resource "aws_ecs_task_definition" "this" {
  for_each                 = local.containers
  family                   = "${local.name}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = local.sizes[each.key][0]
  memory                   = local.sizes[each.key][1]
  execution_role_arn       = aws_iam_role.execution[each.key].arn
  task_role_arn            = each.key == "mcp" ? aws_iam_role.mcp_task.arn : null
  skip_destroy             = true # older revisions stay usable: rollback needs them
  container_definitions = jsonencode([merge(each.value, {
    name             = each.key
    essential        = true
    logConfiguration = local.logs[each.key]
  })])
}

resource "aws_ecs_service" "mcp" {
  name            = "mcp"
  cluster         = aws_ecs_cluster.this.id
  task_definition = aws_ecs_task_definition.this["mcp"].arn
  desired_count   = var.services_enabled ? 1 : 0
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.this["mcp"].id]
    assign_public_ip = true # outbound only: the rules admit the API and nothing else
  }

  service_connect_configuration {
    enabled   = true
    namespace = aws_service_discovery_http_namespace.this.arn
    service {
      port_name = "mcp"
      client_alias {
        port     = 8100
        dns_name = "mcp"
      }
    }
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  depends_on = [aws_route_table_association.public, aws_iam_role_policy.execution]

  lifecycle {
    ignore_changes = [task_definition] # the CI deploy owns it; after a settings change, run the deploy again
  }
}

resource "aws_ecs_service" "web_facing" {
  for_each        = toset(["api", "web"])
  name            = each.key
  cluster         = aws_ecs_cluster.this.id
  task_definition = aws_ecs_task_definition.this[each.key].arn
  desired_count   = var.services_enabled ? 1 : 0
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.this[each.key].id]
    assign_public_ip = true # outbound only: the rules admit the load balancer and nothing else
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.this[each.key].arn
    container_name   = each.key
    container_port   = each.key == "api" ? 8000 : 80
  }

  # The API is a Service Connect client, so the name "mcp" resolves inside its task.
  dynamic "service_connect_configuration" {
    for_each = each.key == "api" ? [1] : []
    content {
      enabled   = true
      namespace = aws_service_discovery_http_namespace.this.arn
    }
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  depends_on = [aws_lb_listener.http, aws_ecs_service.mcp, aws_route_table_association.public, aws_iam_role_policy.execution]

  lifecycle {
    ignore_changes = [task_definition] # the CI deploy owns it; after a settings change, run the deploy again
  }
}
