check: lint typecheck test ## 커밋 전 전체 점검

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run lint-imports

typecheck:
	uv run mypy --strict src

test:
	uv run pytest

spec-check:
	uv run python scripts/verify_spec.py

evals: ## P1-8 밸런스 게이트 (룰봇 n=20)
	uv run python scripts/run_balance_gate.py 20 27000

.PHONY: check lint typecheck test spec-check evals
