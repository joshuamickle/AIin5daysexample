.PHONY: install lint test test-stdlib eval web server hitl-demo tf-validate tf-plan deploy-agents-cli

install:
	uv sync --all-extras --dev

lint:
	uv run ruff check app tests scripts
	uv run mypy app

test-stdlib:
	python3 -m unittest discover -s tests/unit -p "test_core_stdlib.py" -v

test:
	ENVIRONMENT=local SESSION_SERVICE_URI=memory:// uv run pytest tests/unit tests/integration tests/eval/test_eval_harness.py -v

eval:
	uv run adk eval app tests/eval/evalsets/trip_planner_golden.evalset.json --config_file_path tests/eval/eval_config.json

eval-pytest:
	RUN_LIVE_EVALS=1 uv run pytest tests/eval/test_eval_harness.py -v

web:
	uv run adk web .

server:
	uv run uvicorn app.fast_api_app:app --host 0.0.0.0 --port 8080 --reload

hitl-demo:
	uv run python scripts/run_hitl_demo.py

tf-validate:
	cd deployment/terraform && terraform init -backend=false && terraform fmt -check && terraform validate

tf-plan:
	cd deployment/terraform && terraform init && terraform plan

deploy-agents-cli:
	agents-cli deploy --region us-central1
