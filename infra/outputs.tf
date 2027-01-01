output "db_address" {
  value = aws_db_instance.this.address
}
output "db_master_secret_arn" {
  value = aws_db_instance.this.master_user_secret[0].secret_arn
}
output "documents_bucket" {
  value = aws_s3_bucket.documents.bucket
}
output "repositories" {
  value = { for k, r in aws_ecr_repository.this : k => r.repository_url }
}
output "public_subnets" {
  value = aws_subnet.public[*].id
}
output "security_groups" {
  value = { for k, g in aws_security_group.this : k => g.id }
}
