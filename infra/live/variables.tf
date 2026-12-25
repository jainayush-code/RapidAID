variable "alert_email" {
  description = "Where AWS sends spending alerts"
  type        = string
}

variable "monthly_limit_usd" {
  description = "Alerts are sent at 50% and 100% of this. It does not stop the server"
  type        = string
  default     = "45"
}

variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "instance_type" {
  description = "The system needs about 2 GB of memory, and more while it is being built"
  type        = string
  default     = "t3.medium"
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
