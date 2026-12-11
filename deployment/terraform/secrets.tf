# Secret Manager containers — secret versions are populated out-of-band or via CI/CD,
# never hardcoded in Terraform state or source control.
resource "google_secret_manager_secret" "google_api_key" {
  secret_id = "trippilot-google-api-key"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret" "session_db_url" {
  secret_id = "trippilot-session-db-url"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret_iam_member" "app_sa_api_key_accessor" {
  secret_id = google_secret_manager_secret.google_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.app_sa.email}"
}

resource "google_secret_manager_secret_iam_member" "app_sa_db_url_accessor" {
  secret_id = google_secret_manager_secret.session_db_url.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.app_sa.email}"
}
