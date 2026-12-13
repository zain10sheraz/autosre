.DEFAULT_GOAL := help
COMPOSE := docker compose

.PHONY: loadtest seed-demo up-web bench-smoke bench-smoke-record bench-report bench-scenarios baseline agent rca-eval serve-mldetect-train dataset dataset-plan dataset-collect chaos-revert chaos-run chaos-status help install up up-app load up-obs up-all down logs ps llm-ping test lint typecheck check demo bench chaos clean shoplite-repo

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

install: ## Install Python deps and git hooks
	uv sync
	uv run pre-commit install

up: ## Start core services (Postgres + Redis)
	$(COMPOSE) --profile core up -d

up-web: ## AutoSRE API + console as containers (http://localhost:3001)
	docker compose --profile core --profile web up -d --build

seed-demo: ## load 5 recorded demo incidents into the incident store
	uv run python -m api.seed_demo

up-app: ## Start core + ShopLite (orders, payments, inventory)
	$(COMPOSE) --profile core --profile app up -d --build

load: ## Run the Locust load generator (LOAD_USERS=10 by default)
	$(COMPOSE) --profile load up -d loadgen

up-obs: ## Start observability (Prometheus, Loki, Grafana)
	$(COMPOSE) --profile obs up -d

up-all: ## Start everything (watch your RAM)
	$(COMPOSE) --profile core --profile obs up -d

down: ## Stop everything
	$(COMPOSE) --profile core --profile obs --profile app --profile load down

logs: ## Tail logs
	$(COMPOSE) logs -f --tail=100

ps: ## Show running containers and memory
	$(COMPOSE) ps
	@docker stats --no-stream --format "table {{.Name}}\t{{.MemUsage}}" 2>/dev/null || true

llm-ping: ## Check every LLM route in configs/llm.yaml
	uv run python -m gateway.ping

test: ## Run tests
	uv run pytest

lint: ## Lint and format check
	uv run ruff check .
	uv run ruff format --check .

typecheck: ## Type check
	uv run mypy gateway chaos ml agents bench api
	@for s in inventory payments orders; do \
		MYPYPATH=victim-app/common:victim-app/$$s uv run mypy --explicit-package-bases \
			victim-app/$$s/app victim-app/common/shoplite_common || exit 1; \
	done

check: lint typecheck test ## Everything CI runs

chaos: ## Inject a failure and leave it running: make chaos TYPE=memory_leak
	@test -n "$(TYPE)" || (uv run python -m chaos list; echo "usage: make chaos TYPE=<type>"; exit 1)
	uv run python -m chaos inject $(TYPE)

chaos-revert: ## Undo the active failure
	uv run python -m chaos revert

chaos-run: ## Inject, hold under load, revert: make chaos-run TYPE=slow_query DURATION=120
	uv run python -m chaos run $(TYPE) $(if $(DURATION),--duration $(DURATION))

chaos-status: ## Show the active failure and recent runs
	uv run python -m chaos status

dataset-plan: ## List the episodes the dataset collector will record
	uv run python -m ml.dataset plan

dataset-collect: ## Record labelled episodes into data/raw (~2 h, resumable): make dataset-collect
	uv run python -m ml.dataset collect $(if $(ONLY),--only $(ONLY))

rca-eval: ## Tune + evaluate the root-cause ranker, write docs/results/rca.md and data/processed/rca_model.json
	uv run python -m ml.rca.run

serve-ml: ## Serve /detect and /rank on :8100 (needs make detect-train and make rca-eval)
	uv run uvicorn ml.serve.app:app --port 8100

api: ## Control-plane API on :8000 (set AUTOSRE_API_TOKEN in .env to allow approve/reject)
	uv run uvicorn api.main:make_app --factory --host 127.0.0.1 --port 8000

agent: ## Inject a fault (TYPE=bad_config|buggy_commit|memory_leak|...), investigate, revert, score. NOML=1 for LLM-only, NOMEM=1 without incident memory
	uv run python -m agents.run --chaos $(TYPE) $(if $(NOML),--no-ml,) $(if $(NOMEM),--no-memory,)

detect-train: ## Train + evaluate the 3 detectors, log to MLflow, write docs/results/detection.md
	uv run python -m ml.detection.train

dataset: ## Rebuild labelled windows from data/raw (dvc repro, Day 5)
	uv run dvc repro

bench: ## AutoSRE-Bench: run (resumable, LLM replies cached), judge postmortems, write bench/results/latest.md
	uv run python -m bench.ml_baselines
	uv run python -m bench run
	uv run python -m bench.judge
	uv run python -m bench report

bench-smoke: ## The CI eval gate (no LLM, no stack): fails if ranker or recorded agent runs regress
	uv run python -m bench.smoke

bench-smoke-record: ## Refresh the smoke fixtures and baseline from local data and saved runs
	uv run python -m bench.smoke record

bench-report: ## Re-score saved bench runs and rewrite bench/results/latest.md (no LLM, no stack)
	uv run python -m bench report

bench-scenarios: ## Regenerate the scenario YAMLs from data/raw
	uv run python -m bench.build

baseline: ## Timed manual investigation baseline (needs `make up-all`); you play the SRE
	uv run python -m bench.manual

shoplite-repo: ## Create the separate shoplite repo the Fixer opens PRs on (Day 2)
	@test -d victim-app/orders/app || (echo "Build ShopLite first (Day 2)"; exit 1)
	rm -rf /tmp/shoplite && mkdir /tmp/shoplite && tar -C victim-app --exclude=__pycache__ --exclude=.gitkeep -cf - . | tar -C /tmp/shoplite -xf -
	cd /tmp/shoplite && git init -b main && git add . && git commit -m "feat: initial ShopLite" \
		&& gh repo create shoplite --public --source=. --remote=origin --push

demo: ## Whole demo from the browser: stack + API (demo controls) + console on http://localhost:3001
	bash scripts/demo.sh

console: ## Console dev server only (needs `make api` and node)
	cd console && npm run dev

clean: ## Remove caches
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +

loadtest: ## Many simulated visitors against the API (USERS=50 STREAMS=10 DURATION=20); needs AUTOSRE_GUESTS=1
	uv run python scripts/loadtest_api.py --users $(or $(USERS),50) --streams $(or $(STREAMS),0) --seconds $(or $(DURATION),20)
