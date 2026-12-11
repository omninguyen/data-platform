COMPOSE := docker compose -f local/docker-compose.yml

.PHONY: help up init down clean ps logs shell test test-compat test-security

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-15s %s\n", $$1, $$2}'

up: ## Start the local object storage stack and create the buckets
	$(COMPOSE) up -d --wait
	$(MAKE) init

init: ## Create lakehouse buckets and lifecycle rules (idempotent)
	uv run python local/scripts/init_buckets.py

down: ## Stop the stack, keep data
	$(COMPOSE) down

clean: ## Stop the stack and delete all data
	$(COMPOSE) down -v

ps: ## Show service status
	$(COMPOSE) ps

logs: ## Follow logs (SERVICE=s3 to pick one)
	$(COMPOSE) logs -f $(SERVICE)

shell: ## Open weed shell against the local cluster
	$(COMPOSE) exec master weed shell -master=master:9333 -filer=filer:8888

test: ## Run all object storage tests (stack must be up)
	uv run pytest tests/objectstore

test-compat: ## Run only the S3 compatibility tests
	uv run pytest tests/objectstore -m "not security"

test-security: ## Run only the gateway-bypass checks
	uv run pytest tests/objectstore -m security
