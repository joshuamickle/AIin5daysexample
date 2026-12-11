variable "project_id" {
  description = "Target Google Cloud project ID for deploying TripPilot Concierge."
  type        = string
}

variable "region" {
  description = "Primary GCP region for Cloud Run, Cloud SQL, and Artifact Registry."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Cloud Run service and resource name prefix."
  type        = string
  default     = "trippilot-concierge"
}

variable "environment" {
  description = "Deployment environment label (dev, staging, prod)."
  type        = string
  default     = "staging"

  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "environment must be one of: dev, staging, prod."
  }
}

variable "container_image" {
  description = "Full Artifact Registry container image URI deployed to Cloud Run."
  type        = string
  default     = "us-central1-docker.pkg.dev/PROJECT_ID/trippilot-concierge/app:latest"
}

variable "github_repository" {
  description = "GitHub repository in 'owner/repo' format authorized via Workload Identity Federation."
  type        = string
  default     = "joshuamickle/AIin5daysexample"
}

variable "fast_model" {
  description = "Low-latency Gemini model for triage, parallel search, compaction, and self-eval."
  type        = string
  default     = "gemini-2.5-flash"
}

variable "reasoning_model" {
  description = "High-reasoning Gemini model for complex multi-day itinerary synthesis."
  type        = string
  default     = "gemini-2.5-pro"
}

variable "max_single_booking_usd" {
  description = "Hard single-booking spending guardrail cap in USD."
  type        = number
  default     = 15000
}

variable "enable_cloud_dlp" {
  description = "Enable Google Cloud Sensitive Data Protection (DLP) in addition to local PII redaction."
  type        = bool
  default     = true
}

variable "enable_model_armor" {
  description = "Enable Google Cloud Model Armor prompt screening in PolicyAndSafetyGuardrailPlugin."
  type        = bool
  default     = false
}

variable "model_armor_template_id" {
  description = "Optional full resource name of a Cloud Model Armor template."
  type        = string
  default     = ""
}

variable "min_instance_count" {
  description = "Minimum Cloud Run instances (set >= 1 in prod to avoid cold starts)."
  type        = number
  default     = 0
}

variable "max_instance_count" {
  description = "Maximum Cloud Run autoscaling instances."
  type        = number
  default     = 5
}
