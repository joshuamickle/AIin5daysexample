# Least-privilege runtime service account for TripPilot Concierge on Cloud Run.
resource "google_service_account" "app_sa" {
  account_id   = "${var.service_name}-sa"
  display_name = "TripPilot Concierge Runtime Service Account (${var.environment})"
  depends_on   = [google_project_service.enabled_apis]
}

locals {
  app_sa_roles = toset([
    "roles/aiplatform.user",
    "roles/bigquery.dataEditor",
    "roles/cloudsql.client",
    "roles/cloudtrace.agent",
    "roles/dlp.user",
    "roles/logging.logWriter",
  ])
}

resource "google_project_iam_member" "app_sa_roles" {
  for_each = local.app_sa_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.app_sa.email}"
}

# Dedicated CI/CD runner service account authenticated via GitHub OIDC Workload Identity Federation.
resource "google_service_account" "cicd_runner_sa" {
  account_id   = "${var.service_name}-cicd"
  display_name = "TripPilot Concierge GitHub Actions CI/CD Service Account"
  depends_on   = [google_project_service.enabled_apis]
}

locals {
  cicd_sa_roles = toset([
    "roles/artifactregistry.writer",
    "roles/run.admin",
    "roles/iam.serviceAccountUser",
  ])
}

resource "google_project_iam_member" "cicd_sa_roles" {
  for_each = local.cicd_sa_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.cicd_runner_sa.email}"
}

resource "google_iam_workload_identity_pool" "github_pool" {
  workload_identity_pool_id = "${var.service_name}-gh-pool"
  display_name              = "GitHub Actions Pool for TripPilot"
  description               = "Keyless OIDC federation for GitHub Actions CI/CD pipelines."
  depends_on                = [google_project_service.enabled_apis]
}

resource "google_iam_workload_identity_pool_provider" "github_provider" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github_pool.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub Actions OIDC Provider"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.actor"      = "assertion.actor"
    "attribute.repository" = "assertion.repository"
  }

  attribute_condition = "assertion.repository == '${var.github_repository}'"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "github_wif_binding" {
  service_account_id = google_service_account.cicd_runner_sa.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github_pool.name}/attribute.repository/${var.github_repository}"
}
