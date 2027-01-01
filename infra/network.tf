# Public subnets for the Fargate tasks (outbound only, no NAT gateway), private subnets for the load balancer and
# database. Who may connect to what is decided entirely by the rules below.

resource "aws_vpc" "this" {
  cidr_block           = "10.40.0.0/16"
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
}

resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id
}

resource "aws_subnet" "public" {
  count             = 2
  vpc_id            = aws_vpc.this.id
  cidr_block        = "10.40.${count.index}.0/24"
  availability_zone = data.aws_availability_zones.up.names[count.index]
  tags              = { Name = "${local.name}-public-${count.index}" }
}

resource "aws_subnet" "private" {
  count             = 2
  vpc_id            = aws_vpc.this.id
  cidr_block        = "10.40.${10 + count.index}.0/24"
  availability_zone = data.aws_availability_zones.up.names[count.index]
  tags              = { Name = "${local.name}-private-${count.index}" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.this.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.this.id
  }
}

resource "aws_route_table_association" "public" {
  count          = 2
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

data "aws_ec2_managed_prefix_list" "cloudfront" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

locals {
  security_groups = ["alb", "web", "api", "mcp", "setup", "db"]

  # "who -> whom : port". Nothing else is allowed in.
  allowed = {
    alb_to_web  = { from = "alb", to = "web", port = 80 }
    alb_to_api  = { from = "alb", to = "api", port = 8000 }
    api_to_mcp  = { from = "api", to = "mcp", port = 8100 }
    api_to_db   = { from = "api", to = "db", port = 5432 }
    mcp_to_db   = { from = "mcp", to = "db", port = 5432 }
    setup_to_db = { from = "setup", to = "db", port = 5432 }
  }
}

resource "aws_security_group" "this" {
  for_each    = toset(local.security_groups)
  name        = "${local.name}-${each.key}"
  description = "ClaimSense ${each.key}"
  vpc_id      = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "internal" {
  for_each                     = local.allowed
  security_group_id            = aws_security_group.this[each.value.to].id
  referenced_security_group_id = aws_security_group.this[each.value.from].id
  from_port                    = each.value.port
  to_port                      = each.value.port
  ip_protocol                  = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "cloudfront_to_alb" {
  security_group_id = aws_security_group.this["alb"].id
  prefix_list_id    = data.aws_ec2_managed_prefix_list.cloudfront.id
  from_port         = 80
  to_port           = 80
  ip_protocol       = "tcp"
}

# Outbound: tasks need Entra, OpenAI, ECR, Secrets Manager, logs and S3. The database needs none.
resource "aws_vpc_security_group_egress_rule" "out" {
  for_each          = toset([for g in local.security_groups : g if g != "db"])
  security_group_id = aws_security_group.this[each.key].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}
