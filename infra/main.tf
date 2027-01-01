# The ClaimSense stack (Module 12). State is local and gitignored. The account probe in infra/probe is separate.
#   terraform -chdir=infra init && terraform -chdir=infra plan -out=stack.tfplan
#   terraform -chdir=infra test      # mocked provider: no AWS calls

terraform {
  required_version = ">= 1.9"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}

variable "profile" {
  type    = string
  default = "personal"
}

variable "region" {
  type    = string
  default = "us-east-2" # the account's region policy denies ECS, RDS and EC2 in us-east-1 (D-024)
}

provider "aws" {
  region  = var.region
  profile = var.profile
  default_tags {
    tags = { project = local.name }
  }
}

locals {
  name = "claimsense"
}

data "aws_availability_zones" "up" {
  state = "available"
}

data "aws_caller_identity" "current" {}
