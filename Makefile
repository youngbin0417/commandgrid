NODE_BIN ?= $(HOME)/.cache/nodejs/node-v22.14.0-linux-x64/bin
NPM ?= $(if $(wildcard $(NODE_BIN)/npm),PATH=$(NODE_BIN):$$PATH npm,npm)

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

web: ## 웹 UI 타입체크·단위 테스트·빌드 → web/dist
	cd web && $(NPM) ci --no-audit --no-fund
	cd web && $(NPM) run typecheck
	cd web && $(NPM) run test
	cd web && $(NPM) run build

web-dev: ## Vite 개발 서버(프록시: match serve 8080 / replay serve 8081)
	cd web && $(NPM) run dev

evals: ## P1-8 밸런스 게이트 (룰봇 n=20)
	uv run python scripts/run_balance_gate.py 20 27000

.PHONY: check lint typecheck test spec-check web web-dev evals
