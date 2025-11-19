.PHONY: up down test build deploy lint migrate init-secrets clean

# Generate all secrets
init-secrets:
	@echo "Generating secrets..."
	@mkdir -p secrets
	@openssl rand -base64 32 > secrets/db_password.txt
	@openssl rand -base64 32 > secrets/redis_password.txt
	@openssl rand -base64 32 > secrets/swift_password.txt
	@openssl rand -base64 64 > secrets/netbox_secret.txt
	@openssl rand -base64 32 > secrets/grafana_password.txt
	@chmod 600 secrets/*
	@echo "Secrets generated successfully"

# Start full stack
up: init-secrets
	@echo "Starting StackGuardian..."
	@docker-compose up -d --build
	@until curl -sf http://localhost:8000/health > /dev/null; do \
		echo "Waiting for API..."; \
		sleep 5; \
	done
	@echo "StackGuardian ready at http://localhost:8000"
	@echo "Grafana at http://localhost:3000 (admin/admin)"
	@echo "MinIO at http://localhost:9001 (stackguardian/swift)"
	@echo "NetBox at http://localhost:8001 (admin/admin)"

# Stop stack
down:
	@docker-compose down -v --remove-orphans
	@echo "Stack stopped"

# Clean everything
clean: down
	@rm -rf secrets/
	@docker system prune -f

# Run tests with coverage
test:
	@docker-compose exec api pytest tests/ -v --cov=src --cov-report=html --cov-fail-under=85

# Lint code
lint:
	@black src/
	@flake8 src/
	@mypy src/

# Database migrations
migrate:
	@docker-compose exec api alembic revision --autogenerate -m "$(message)"
	@docker-compose exec api alembic upgrade head

# Build production images
build:
	@docker build -t stackguardian/api:latest -f src/api/Dockerfile .
	@echo "Production image built successfully"

# Deploy to Kubernetes
deploy:
	@kubectl apply -f k8s/namespace.yaml
	@kubectl create secret generic stackguardian-secrets \
		--from-file=secrets/ \
		--dry-run=client -o yaml | kubectl apply -f -
	@kubectl apply -f k8s/production.yaml
	@kubectl rollout status deployment/stackguardian-api -n stackguardian

# CI pipeline
ci: lint test build
	@echo "CI pipeline passed"

# View logs
logs:
	@docker-compose logs -f api

# Backup database
backup-db:
	@docker-compose exec postgres pg_dump -U stackguardian stackguardian > backup_$(shell date +%Y%m%d_%H%M%S).sql
	@echo "Database backup created successfully"

# Seed sample data
seed:
	@docker-compose exec api python scripts/seed_data.py
	@echo "Sample data seeded successfully"

# Cleanup old audit logs (7-year retention)
cleanup-audit:
	@docker-compose exec api python scripts/cleanup_old_audit_logs.py
	@echo "Audit log cleanup completed successfully"


