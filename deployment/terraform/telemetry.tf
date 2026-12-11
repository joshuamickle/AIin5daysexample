locals {
  telemetry_dataset_id = replace("${var.service_name}_${var.environment}_telemetry", "-", "_")
}

resource "google_bigquery_dataset" "telemetry" {
  dataset_id  = local.telemetry_dataset_id
  location    = var.region
  description = "Structured AgentOps observability logs (intent vs outcome, routing, guardrails) for TripPilot Concierge."
  depends_on  = [google_project_service.enabled_apis]
}

resource "google_logging_project_sink" "trippilot_bq_sink" {
  name        = "${var.service_name}-${var.environment}-bq-sink"
  destination = "bigquery.googleapis.com/projects/${var.project_id}/datasets/${google_bigquery_dataset.telemetry.dataset_id}"
  filter      = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"${var.service_name}-${var.environment}\""

  unique_writer_identity = true

  bigquery_options {
    use_partitioned_tables = true
  }
}

resource "google_bigquery_dataset_iam_member" "sink_bq_writer" {
  dataset_id = google_bigquery_dataset.telemetry.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = google_logging_project_sink.trippilot_bq_sink.writer_identity
}
