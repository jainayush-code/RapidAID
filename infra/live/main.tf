# The live demo on one small server. Read README.md first: `terraform apply` costs money.

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}

provider "aws" {
  region = var.region
  default_tags { tags = { Project = "rapidaid" } }
}

data "aws_caller_identity" "me" {}
data "aws_vpc" "default" { default = true }
data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
}

locals {
  # sslip.io turns an address into a name, which a certificate needs. A real domain is optional.
  site    = var.domain != "" ? var.domain : "${replace(aws_eip.server.public_ip, ".", "-")}.sslip.io"
  secrets = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.me.account_id}:parameter/rapidaid"
}

# --- Network: only the web is open. There is no SSH; Session Manager is used instead. ---

resource "aws_eip" "server" { domain = "vpc" }

resource "aws_security_group" "server" {
  name_prefix = "rapidaid-"
  description = "Web traffic in, everything out"
  vpc_id      = data.aws_vpc.default.id
  lifecycle { create_before_destroy = true }
}

resource "aws_vpc_security_group_ingress_rule" "web" {
  for_each          = toset(["80", "443"])
  security_group_id = aws_security_group.server.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = each.value
  to_port           = each.value
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.server.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

# --- Backups: private, encrypted, and kept when the server is replaced. ---

resource "aws_s3_bucket" "backups" {
  bucket_prefix = "rapidaid-backups-"
}

resource "aws_s3_bucket_public_access_block" "backups" {
  bucket                  = aws_s3_bucket.backups.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "backups" {
  bucket = aws_s3_bucket.backups.id
  rule {
    id     = "keep-two-weeks"
    status = "Enabled"
    filter {}
    expiration { days = 14 }
  }
}

# --- What the server may do: read and create its own secrets, and store backups. ---

resource "aws_iam_role" "server" {
  name_prefix = "rapidaid-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "session_manager" {
  role       = aws_iam_role.server.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "server" {
  role = aws_iam_role.server.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ssm:GetParameter", "ssm:PutParameter"]
        Resource = "${local.secrets}/*"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:GetObject"]
        Resource = "${aws_s3_bucket.backups.arn}/*"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = aws_s3_bucket.backups.arn
      },
    ]
  })
}

resource "aws_iam_instance_profile" "server" {
  name_prefix = "rapidaid-"
  role        = aws_iam_role.server.name
}

# --- The server ---

resource "aws_instance" "server" {
  ami                    = data.aws_ssm_parameter.ubuntu.value
  instance_type          = var.instance_type
  iam_instance_profile   = aws_iam_instance_profile.server.name
  vpc_security_group_ids = [aws_security_group.server.id]
  user_data = templatefile("${path.module}/first-boot.sh", {
    repository = var.repository
    site       = local.site
    bucket     = aws_s3_bucket.backups.bucket
    region     = var.region
  })

  root_block_device {
    volume_size = 30
    volume_type = "gp3"
    encrypted   = true
  }
  metadata_options { http_tokens = "required" }
  dynamic "credit_specification" {
    for_each = startswith(var.instance_type, "t") ? [1] : [] # other types have no such setting
    content { cpu_credits = "standard" }                     # slower when busy, never a surprise bill
  }
  lifecycle { ignore_changes = [ami, user_data] } # a new Ubuntu must not replace the database
  tags = { Name = "rapidaid" }
}

resource "aws_eip_association" "server" {
  instance_id   = aws_instance.server.id
  allocation_id = aws_eip.server.id
}

# --- An email before the bill grows ---

resource "aws_budgets_budget" "monthly" {
  name         = "rapidaid-monthly"
  budget_type  = "COST"
  limit_amount = var.monthly_limit_usd
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = { half = [50, "ACTUAL"], full = [100, "ACTUAL"], soon = [100, "FORECASTED"] }
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value[0]
      threshold_type             = "PERCENTAGE"
      notification_type          = notification.value[1]
      subscriber_email_addresses = [var.alert_email]
    }
  }
}
