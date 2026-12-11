# TripPilot Concierge — Synthetic Travel & Trip Planner Agent

> **Synthetic Demonstration Notice:** TripPilot Concierge is a strictly synthetic/toy Concierge Agent built for the **AI in 5 Days Assessment**. All airlines, hotels, destination guides, advisories, and booking confirmations come from fabricated toy catalogs. No real payments, customer records, internal systems, or hardcoded credentials exist in this repository.

TripPilot Concierge is a production-structured multi-agent travel and trip planning assistant built with **Python Google Agent Development Kit (`google-adk`)**, demonstrating end-to-end **AgentOps** best practices across tool design, context & memory engineering, multi-agent orchestration, observability, security, automated evaluation, and Infrastructure as Code.

---

## Architecture Overview

```mermaid
flowchart TD
    User["Traveler Prompt"] --> Guard["PolicyAndSafetyGuardrailPlugin + PIIRedactor"]
    Guard --> Coord["trip_coordinator (LlmAgent · Gemini Flash)"]
    Coord -->|"Plan trip"| Pipe["trip_planning_pipeline (SequentialAgent)"]
    Coord -->|"Book / Cancel"| Book["booking_concierge_agent (LlmAgent · Gemini Flash)"]
    Coord -->|"Recall / Save Prefs"| Mem["PreloadMemoryTool + save_traveler_preference_profile"]

    subgraph Pipe["trip_planning_pipeline (SequentialAgent)"]
        Fanout["research_fanout (ParallelAgent · Flash)"]
        Arch["itinerary_architect_agent (LlmAgent · Gemini Pro)"]
        Loop["itinerary_refinement_loop (LoopAgent · max 2)"]
        Fanout --> Arch --> Loop
    end

    subgraph Fanout["research_fanout (ParallelAgent)"]
        Flt["flight_research_agent"]
        Htl["hotel_research_agent"]
        Dst["destination_research_agent"]
    end

    subgraph Loop["itinerary_refinement_loop (LoopAgent)"]
        Eval["itinerary_self_eval_agent (Flash · SelfEvalReport)"]
        Esc["EscalationChecker (BaseAgent)"]
        Rev["itinerary_reviser_agent (Pro)"]
        Eval --> Esc --> Rev
    end

    Book --> HITL["HITL Gate: require_confirmation + request_confirmation"]
    HITL -->|"Human Approved"| Ledger["SQLite Synthetic Booking Ledger"]
    Coord -->|"Non-blocking after_run_callback"| AsyncMem["AsyncMemoryConsolidator (asyncio worker + PII scrub)"]
```

---

## AgentOps Rubric Coverage Map

Every criterion from the AgentOps Code Review Matrix is implemented with concrete, testable code:

| Category | Criterion | Implementation Evidence |
| --- | --- | --- |
| **1. Tool & Interface Design** | Comprehensive Tool Docstrings | Google-style docstrings describing purpose, formats, and return schemas across [`app/tools/`](app/tools/) |
| | Descriptive Naming | Specific verb-noun tools: `search_roundtrip_flights`, `search_boutique_hotels`, `retrieve_curated_destination_guides`, `check_travel_advisory_and_visa_rules`, `calculate_trip_budget_breakdown`, `reserve_travel_package_with_payment`, `cancel_confirmed_reservation`, `save_traveler_preference_profile` |
| | Explicit JSON Schemas | Strict Pydantic v2 `extra="forbid"` input/output schemas and validators in [`app/schemas.py`](app/schemas.py) + `output_schema=SelfEvalReport` on [`itinerary_self_eval_agent`](app/agents/planning_pipeline.py) |
| | Guided Error Handling | Structured `ToolErrorResponse` with `recovery_instructions` & `suggested_alternatives` in [`app/schemas.py`](app/schemas.py) and all tool modules + ADK `ReflectAndRetryToolPlugin` in [`app/agent.py`](app/agent.py) |
| **2. Context & Memory** | Robust System Instructions | Constitutional prompt rules via `GLOBAL_CONSTITUTION` (`GlobalInstructionPlugin`) and role-specific prompts in [`app/prompts.py`](app/prompts.py) |
| | History Compaction | ADK `EventsCompactionConfig` (sliding window + token threshold + `LlmEventSummarizer`) and `ContextCacheConfig` in [`app/context/compaction.py`](app/context/compaction.py) |
| | Persistent Session State | ADK `DatabaseSessionService` (SQLite locally / Cloud SQL PostgreSQL or `VertexAiSessionService` in GCP) in [`app/storage/session_factory.py`](app/storage/session_factory.py), persistent SQLite TF-IDF vector store + Vertex AI Search adapter in [`app/storage/vector_store.py`](app/storage/vector_store.py), and persistent SQLite / Vertex AI Memory Bank in [`app/storage/memory_service.py`](app/storage/memory_service.py) |
| | Async Memory Operations | Non-blocking `asyncio.Queue` background worker (`AsyncMemoryConsolidator`) in [`app/memory/async_consolidator.py`](app/memory/async_consolidator.py), triggered by `after_run_callback` and `save_traveler_preference_profile` |
| **3. Orchestration & Logic** | Multi-Agent Patterns | Coordinator (`LlmAgent`), `SequentialAgent`, `ParallelAgent` fan-out, `LoopAgent` with custom `EscalationChecker(BaseAgent)`, and booking specialist under [`app/agents/`](app/agents/) |
| | Strategic Model Routing | `ModelRouter` and `ModelRoutingPlugin` in [`app/routing/model_router.py`](app/routing/model_router.py): `gemini-2.5-flash` for fast triage/research/eval/compaction, `gemini-2.5-pro` for complex multi-day synthesis & dynamic multi-city escalation |
| | Guardrails & Policy Plugins | `PolicyAndSafetyGuardrailPlugin` in [`app/plugins/guardrails.py`](app/plugins/guardrails.py) (prompt injection blocking, spending caps, output grounding check, optional Cloud Model Armor) + in-pipeline `itinerary_self_eval_agent` |
| | Human-in-the-Loop Hooks | Dual-layer HITL stop (`FunctionTool(..., require_confirmation=...)` + `tool_context.request_confirmation(...)` + `ResumabilityConfig(is_resumable=True)`) in [`app/tools/booking_tools.py`](app/tools/booking_tools.py) and [`scripts/run_hitl_demo.py`](scripts/run_hitl_demo.py) |
| **4. Observability & Tracing** | Structured JSON Logging | Cloud Logging–compatible JSON formatter with zero bare `print()` statements in [`app/observability/logging.py`](app/observability/logging.py) |
| | Intent vs. Outcome Capture | `IntentOutcomeObservabilityPlugin` & `IntentOutcomeTracker` in [`app/plugins/observability.py`](app/plugins/observability.py) correlating `action_intent` (`before_tool_callback`) and `action_outcome` (`after_tool_callback` / `on_tool_error_callback`) via `action_correlation_id` |
| | Distributed Tracing | OpenTelemetry tracing (`CloudTraceSpanExporter`, OTLP, Console) in [`app/observability/tracing.py`](app/observability/tracing.py) + `otel_to_cloud=True` in [`app/fast_api_app.py`](app/fast_api_app.py) with trace/span IDs injected into JSON logs |
| | PII Redaction | Dual-layer `PIIRedactor` (Google Cloud DLP `dlp_v2` + deterministic local regex & Luhn credit card scrubber) in [`app/security/pii_redactor.py`](app/security/pii_redactor.py) wired into logging, tool telemetry, model output guardrails, and async memory persistence |
| **5. Infrastructure & CI/CD** | Automated Evaluation Suites | Golden ADK evalset [`trip_planner_golden.evalset.json`](tests/eval/evalsets/trip_planner_golden.evalset.json), [`eval_config.json`](tests/eval/eval_config.json), [`test_eval_harness.py`](tests/eval/test_eval_harness.py), plus deterministic unit & integration suites in [`tests/`](tests/) |
| | Infrastructure as Code | Modular Terraform under [`deployment/terraform/`](deployment/terraform/) (Cloud Run v2, Cloud SQL, Secret Manager, Artifact Registry, WIF IAM, Cloud Logging -> BigQuery sink), [`Dockerfile`](Dockerfile), `[tool.agents-cli]` config in [`pyproject.toml`](pyproject.toml), and GitHub Actions [CI](.github/workflows/ci.yml) / [CD](.github/workflows/cd.yml) |
| | Secure Secret Management | Zero hardcoded secrets; [`SecretManagerClient`](app/security/secrets.py) with GCP Secret Manager API + TTL caching, Cloud Run `secret_key_ref` mounts in [`deployment/terraform/service.tf`](deployment/terraform/service.tf), and CI secret hygiene check |

---

## Quickstart (Local Development)

### 1. Prerequisites
- Python **3.12+**
- [`uv`](https://docs.astral.sh/uv/getting-started/installation/) (recommended)
- A Google AI Studio API key (local dev) **or** Google Cloud ADC with Vertex AI enabled

### 2. Install & Configure
```bash
git clone https://github.com/joshuamickle/AIin5daysexample.git
cd AIin5daysexample

cp .env.example .env
# Edit .env locally to set GOOGLE_API_KEY (or GOOGLE_GENAI_USE_VERTEXAI=true + GOOGLE_CLOUD_PROJECT)

uv sync --all-extras --dev
```

### 3. Run Deterministic Tests (Offline / Zero LLM Spend)
```bash
# Full unit + integration + eval-schema test suite
make test

# Stdlib-only core tests (runs even without installing packages)
make test-stdlib
```

### 4. Launch the ADK Interactive Web UI
```bash
make web
# Equivalent to: uv run adk web .
```
Or run the interactive **Human-in-the-Loop (HITL) booking demo** in the terminal:
```bash
make hitl-demo
```

### 5. Run the Automated ADK Golden Evaluation Suite
```bash
# Using ADK CLI
make eval

# Or via pytest harness (requires Gemini/Vertex credentials)
make eval-pytest
```

---

## Deploying to Google Cloud (Terraform + Cloud Run + Agents CLI)

### Option A: Terraform + GitHub Actions CI/CD
```bash
cd deployment/terraform
cp terraform.tfvars.example terraform.tfvars
# Update project_id, region, and container_image in terraform.tfvars

terraform init
terraform validate
terraform plan
terraform apply
```
After `terraform apply`, configure the GitHub Actions repository variables and secrets using Terraform's outputs (`workload_identity_provider`, `cicd_service_account_email`, `runtime_service_account_email`), and populate secret versions in GCP Secret Manager (never commit secrets to Git):
```bash
echo -n "YOUR_API_KEY" | gcloud secrets versions add trippilot-google-api-key --data-file=-
```

### Option B: Google Agents CLI (`agents-cli`)
This project includes `[tool.agents-cli]` metadata in `pyproject.toml`, `app/fast_api_app.py`, and Terraform IaC:
```bash
# Inspect project config
agents-cli info

# Run a quick local test prompt
agents-cli run "Plan a 4-day Tokyo culinary and museum trip from SFO for 2 under $3,400"

# Deploy to Cloud Run
agents-cli deploy --project YOUR_GCP_PROJECT_ID --region us-central1
```

---

## Optional Demo Walkthrough Script (3–4 Minutes)

If recording an optional public walkthrough video for the assessment:
1. **Problem & Architecture (45s):** Walk through the Mermaid diagram above — why travel planning benefits from parallel research (`ParallelAgent`), Pro synthesis + Flash self-eval loop (`SequentialAgent` + `LoopAgent`), and HITL confirmation before payment.
2. **Code Walkthrough (90s):** Highlight strict Pydantic schemas & guided errors (`app/schemas.py`, `app/tools/flight_tools.py`), compaction + async memory (`app/context/compaction.py`, `app/memory/async_consolidator.py`), guardrails + PII redaction (`app/plugins/guardrails.py`, `app/security/pii_redactor.py`), intent-vs-outcome tracing (`app/plugins/observability.py`), and Terraform + GitHub Actions (`deployment/terraform/`, `.github/workflows/`).
3. **Live Demo (60s):** Run `make web` or `make hitl-demo` showing a Tokyo itinerary plan, structured JSON logs with redacted PII, and the HITL pause -> approve/decline booking flow.
4. **Automated Tests & Evals (30s):** Run `make test` and show `tests/eval/evalsets/trip_planner_golden.evalset.json`.
