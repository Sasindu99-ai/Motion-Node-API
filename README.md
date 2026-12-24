# Motion-Node-API

Django + Django REST Framework + PostgreSQL backend for MotionNode.

## Local Setup

1. Ensure PostgreSQL is running from the `Motion-Node` workspace root (`docker compose up -d db`).
2. Copy `.env.example` to `.env`.
3. Install dependencies and run migrations:

```bash
uv sync --locked
uv run python manage.py migrate
uv run python manage.py runserver
```

Health check: `GET http://localhost:8000/api/v1/health/`

## Quality Gate

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy .
uv run python manage.py makemigrations --check --dry-run
uv run pytest
uv run python manage.py spectacular --file schema.yml --fail-on-warn
```
