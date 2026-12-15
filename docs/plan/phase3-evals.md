# Phase 3 — Evals 하네스·토너먼트 리포트·`[T2]` 실측 게이트 (계획, 2026-12-15)

- **목표**: 서로 다른 모델(과 룰봇)을 같은 시드·시나리오에서 진영 스왑으로 붙여 §8.2 지표를
  전부 산출하고, `evals/report.json`·`evals/report.md` 비교 리포트로 남긴다. 실 모델 호출은
  `CG_ALLOW_REAL=1` + `CG_MAX_USD` 상한 없이는 **코드가 거부**한다(모의 성공 금지).
- **건드릴 파일**: `src/commandgrid/evals/`(신규 — `metrics`·`matrix`·`gate`·`runner`·`pilot`·`report`),
  `harness/runner.py`(틱 훅 1개 + 판단 지연 p50/p95 계상), `cli.py`(`cg eval run|compare`),
  `evals/smoke.toml`·`evals/t2-gate.toml`, `scripts/verify_spec.py`(`RUNTIME_MODULES`),
  `pyproject.toml`(import-linter 계약 1개), `Makefile`(타겟 추가), `SPEC.md` §8·§9·§10·§12,
  `AGENTS.md`, `README.md`, `tests/`.
- **테스트**: `tests/unit/test_evals_metrics.py`(Wilson CI·집계·null 지표), `test_evals_matrix.py`
  (TOML·시드 파싱·토너먼트·스왑), `test_evals_gate.py`(`CG_ALLOW_REAL`·`CG_MAX_USD`·예산 중단),
  `tests/integration/test_evals_suite.py`(스텁 서버 스위트·리포트·스크립트 인간 A/B),
  `tests/integration/test_cli_eval.py`(CLI 왕복).
- **검증 명령**: `make check` → `uv run python scripts/verify_spec.py` → `uv run lint-imports` →
  `uv run cg eval run --matrix evals/smoke.toml --out evals` → (선택) `.env` 로드 후
  `CG_ALLOW_REAL=1 CG_MAX_USD=0.05 uv run cg eval run --matrix evals/t2-gate.toml --out runs/evals/t2`
  → `cd web && npm run typecheck && npm run test`.
- **위험**: (1) `core/`·`scenarios/`·`evals/balance.json`·`golden/hashes.json` 무수정 —
  계수·해시가 움직이면 Phase 1 기준선이 깨진다. (2) `cost_usd_milli`가 1/1000 USD 정수라
  싼 모델 단가를 표현하지 못한다 → 게이트는 `[budget]` 단가가 0이면 실측을 거부하고,
  T2 설정은 **상한(보수적) 단가**를 쓴다(리포트에 명시). (3) 스텁·룰봇 결과를 `[T2]`로 올리지
  않는다 — `evidence`는 게이트 통과 + `real = true`일 때만 `T2`. (4) `.env` 키는 읽기만 하고
  출력·커밋하지 않는다(N-13).
