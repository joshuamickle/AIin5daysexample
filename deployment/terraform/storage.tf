resource "google_artifact_registry_repository" "app_repo" {
  location      = var.region
  repository_id = var.service_name
  description   = "Container images for TripPilot Concierge."
  format        = "DOCKER"
  depends_on    = [google_project_service.enabled_apis]
}

resource "random_password" "session_db_password" {
  length  = 24
  special = false
}

# Persistent PostgreSQL instance backing ADK DatabaseSessionService in production.
resource "google_sql_database_instance" "sessions_db" {
  name                = "${var.service_name}-sessions-${var.environment}"
  database_version    = "POSTGRES_16"
  region              = var.region
  deletion_protection = var.environment == "prod"

  settings {
    tier              = "db-f1-micro"
    availability_type = var.environment == "prod" ? "REGIONAL" : "ZONAL"

    backup_configuration {
      enabled = true
    }
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_sql_database" "sessions" {
  name     = "trippilot_sessions"
  instance = google_sql_database_instance.sessions_db.name
}

resource "google_sql_user" "sessions_user" {
  name     = "trippilot_app"
  instance = google_sql_database_instance.sessions_db.name
  password = random_password.session_db_password.result
}

# Store the assembled PostgreSQL connection URI inside Secret Manager (never plaintext env vars).
resource "google_secret_manager_secret_version" "session_db_url_version" {
  secret = google_secret_manager_secret.session_db_url.id
  secret_data = format(
    "postgresql+asyncpg://%s:%s@/%s?host=/cloudsql/%s",
    google_sql_user.sessions_user.name,
    random_password.session_db_password.result,
    google_sql_database.sessions.name,
    google_sql_database_instance.sessions_db.connection_name,
  )
}

resource "google_storage_bucket" "telemetry_logs" {
  name                        = "${var.project_id}-${var.service_name}-logs-${var.environment}"
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = var.environment != "prod"

  lifecycle_rule {
    condition {
      age = 30
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_storage_bucket_iam_member" "app_sa_logs_writer" {
  bucket = google_storage_bucket.telemetry_logs.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.app_sa.email}"
}
