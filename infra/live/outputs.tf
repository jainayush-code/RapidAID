output "address" {
  description = "The first start takes about 15 minutes"
  value       = "https://${local.site}"
}

output "server_ip" {
  value = aws_eip.server.public_ip
}

output "open_a_shell" {
  value = "aws ssm start-session --region ${var.region} --target ${aws_instance.server.id}"
}

output "backups" {
  value = "s3://${aws_s3_bucket.backups.bucket}"
}
