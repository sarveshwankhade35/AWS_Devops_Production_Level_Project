output "aws_region" {
  value = var.aws_region
}

output "cluster_name" {
  value = aws_eks_cluster.main.name
}

output "vpc_id" {
  value = aws_vpc.main.id
}

output "tasks_table_name" {
  value = aws_dynamodb_table.tasks.name
}

output "tasks_table_parameter" {
  value = aws_ssm_parameter.tasks_table.name
}

output "ecr_repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "app_irsa_role_arn" {
  value = aws_iam_role.app.arn
}

output "load_balancer_controller_role_arn" {
  value = aws_iam_role.load_balancer_controller.arn
}

output "cluster_autoscaler_role_arn" {
  value = aws_iam_role.cluster_autoscaler.arn
}

output "efs_file_system_id" {
  value = aws_efs_file_system.shared.id
}

output "regional_waf_arn" {
  value = aws_wafv2_web_acl.regional.arn
}

output "frontend_bucket" {
  value = aws_s3_bucket.frontend.bucket
}

output "cloudfront_domain" {
  value = aws_cloudfront_distribution.frontend.domain_name
}

output "cloudfront_distribution_id" {
  value = aws_cloudfront_distribution.frontend.id
}

output "pipeline_source_bucket" {
  value = aws_s3_bucket.pipeline_source.bucket
}

output "pipeline_name" {
  value = aws_codepipeline.app.name
}

output "daily_report_lambda_name" {
  value = aws_lambda_function.daily_report.function_name
}

output "daily_report_secret_arn" {
  value = aws_secretsmanager_secret.report_signing_key.arn
}

output "cloudtrail_bucket" {
  value = aws_s3_bucket.cloudtrail.bucket
}
