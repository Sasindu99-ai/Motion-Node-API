## Summary
<!-- Describe what this PR changes and why -->

## Linked Issues
Closes #

## Checks Run
- [ ] `uv run ruff check .`
- [ ] `uv run ruff format --check .`
- [ ] `uv run mypy .`
- [ ] `uv run python manage.py makemigrations --check --dry-run`
- [ ] `uv run pytest`
- [ ] `uv run python manage.py check --deploy --fail-level WARNING`

## Checklist
- [ ] Target branch is `dev` (or `main` / `prod` for release)
- [ ] No `.env`, secrets, or credentials committed
