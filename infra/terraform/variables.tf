variable "domain" {
  description = "Console hostname in the public Route 53 zone. Replace the example before a real run."
  type        = string
  default     = "jarvis.example.com"
}

variable "zone_id" {
  description = "Existing public Route 53 hosted zone for the console and ACM DNS validation."
  type        = string
}

variable "owner_sub" {
  description = "Cognito sub of the one permitted user in the retained Jarvis pool."
  type        = string
  validation {
    condition     = can(regex("^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$", var.owner_sub))
    error_message = "Provide the owner's Cognito UUID."
  }
}

variable "image_digest" {
  description = "Digest of the linux/amd64 Jarvis image in the retained ECR repository."
  type        = string
  validation {
    condition     = can(regex("^sha256:[a-f0-9]{64}$", var.image_digest))
    error_message = "Provide an immutable sha256 image digest."
  }
}

variable "restore_snapshot_identifier" {
  description = "Final RDS snapshot from a previous run. Null creates an empty database."
  type        = string
  default     = null
  nullable    = true
}

data "terraform_remote_state" "retained" {
  backend = "local"
  config  = { path = "${path.module}/retained/terraform.tfstate" }
}

data "aws_caller_identity" "current" {}

locals {
  name     = "jarvis-pilot"
  region   = "us-west-2"
  retained = data.terraform_remote_state.retained.outputs.jarvis
  origin   = "https://${var.domain}"
  image    = "${local.retained.repository_url}@${var.image_digest}"
}

resource "terraform_data" "run" {
  # New id on each fresh run. Changing restore source also gets a new final-snapshot name.
  triggers_replace = var.restore_snapshot_identifier
  lifecycle {
    precondition {
      condition     = data.aws_caller_identity.current.account_id == local.retained.account_id
      error_message = "The temporary and retained stacks must use the same AWS account."
    }
  }
}
