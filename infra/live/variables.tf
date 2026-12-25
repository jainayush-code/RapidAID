variable "alert_email" {
  description = "Where AWS sends spending alerts"
  type        = string
}

variable "monthly_limit_usd" {
  description = "Alerts are sent at 50% and 100% of this. It does not stop the server"
  type        = string
  default     = "30"
}

variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "instance_type" {
  description = "t3.small is in the AWS free plan. If it is too slow, change to t3.medium (4 GB)"
  type        = string
  default     = "t3.small"
}

variable "domain" {
  description = "Optional. Point its A record at the server_ip output"
  type        = string
  default     = ""
}

variable "repository" {
  type    = string
  default = "https://github.com/jainayush-code/RapidAID.git"
}
