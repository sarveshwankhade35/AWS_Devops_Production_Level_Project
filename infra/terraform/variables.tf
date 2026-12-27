variable "aws_region" {
  description = "AWS region for the application stack. CloudFront certificates use us-east-1."
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Short lowercase project identifier used in resource names."
  type        = string
  default     = "taskboard"
}

variable "environment" {
  description = "Environment label."
  type        = string
  default     = "practice"
}

variable "admin_cidr" {
  description = "Your public IPv4 CIDR allowed to reach the EKS Kubernetes API, for example 203.0.113.10/32."
  type        = string
}

variable "node_desired_size" {
  description = "Initial EKS managed node group size."
  type        = number
  default     = 2
  validation {
    condition     = var.node_desired_size >= 1 && var.node_desired_size <= 4
    error_message = "node_desired_size must be between 1 and 4."
  }
}

variable "app_domain" {
  description = "Optional fully qualified UI domain already present in the supplied Route 53 hosted zone."
  type        = string
  default     = ""
}

variable "route53_zone_id" {
  description = "Optional public Route 53 hosted zone ID for app_domain."
  type        = string
  default     = ""
}

variable "api_origin_domain" {
  description = "ALB DNS hostname created by the Kubernetes Ingress. Set after installing the AWS Load Balancer Controller."
  type        = string
  default     = ""
}

variable "lambda_schedule" {
  description = "EventBridge schedule expression for the daily task-count report."
  type        = string
  default     = "rate(1 day)"
}

variable "enable_guardduty" {
  description = "Create a GuardDuty detector. Enable only after GuardDuty is available and subscribed for this account and region."
  type        = bool
  default     = false
}
