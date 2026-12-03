.PHONY: setup up down logs backend-test frontend-test lint build

setup:
	python3 scripts/setup_env.py

up:
	docker compose up --build

down:
	docker compose down

logs:
	docker compose logs --tail=100 -f backend worker

backend-test:
	cd backend && .venv/bin/python -m pytest -q

frontend-test:
	cd frontend && npm run test

lint:
	cd backend && .venv/bin/ruff check app tests
	cd frontend && npm run lint && npm run typecheck

build:
	cd frontend && npm run build
	docker compose build
