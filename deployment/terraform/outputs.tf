output "cloud_run_service_url" {
  description = "HTTPS endpoint for the deployed TripPilot Concierge Cloud Run service."
  value       = google_cloud_run_v2_service.trippilot.uri
}

output "runtime_service_account_email" {
  description = "Least-privilege runtime service account attached to Cloud Run."
  value       = google_service_account.app_sa.email
}

output "cicd_service_account_email" {
  description = "Service account impersonated by GitHub Actions via Workload Identity Federation."
  value       = google_service_account.cicd_runner_sa.email
}

output "workload_identity_provider" {
  description = "WIF provider resource name to configure as GitHub Actions secret WIF_PROVIDER."
  value       = google_iam_workload_identity_pool_provider.github_provider.name
}

output "artifact_registry_repository" {
  description = "Artifact Registry Docker repository URI."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.app_repo.repository_id}"
}

output "telemetry_bigquery_dataset" {
  description = "BigQuery dataset receiving structured JSON AgentOps logs."
  value       = google_bigquery_dataset.telemetry.dataset_id
}
