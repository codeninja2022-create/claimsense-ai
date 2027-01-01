variable "image_tag" {
  type    = string
  default = "latest"
}

variable "services_enabled" {
  type        = bool
  default     = false
  description = "false: services exist with 0 tasks (before images and data, or to stop Fargate charges)"
}

# Written to the gitignored infra/entra.auto.tfvars by `python -m scripts.deploy tfvars`. Identifiers, not secrets.
variable "entra_env" {
  type        = map(string)
  description = "ENTRA_* settings shared by the API and MCP"
  validation {
    condition     = alltrue([for k in ["ENTRA_TENANT_ID", "ENTRA_API_CLIENT_ID", "ENTRA_MCP_CLIENT_ID", "ENTRA_WEB_CLIENT_ID"] : try(var.entra_env[k] != "", false)])
    error_message = "entra_env needs the tenant id and the web, API and MCP client ids."
  }
  validation {
    condition     = !contains(keys(var.entra_env), "ENTRA_API_CLIENT_SECRET")
    error_message = "The client secret comes from Secrets Manager, never from a variable."
  }
}

variable "recommendation_mode" {
  type    = string
  default = "mock"
  validation {
    condition     = contains(["mock", "live"], var.recommendation_mode)
    error_message = "mock or live"
  }
}

variable "mock_run_delay_seconds" {
  type    = number
  default = 0
}
