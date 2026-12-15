# Phase 4 P4-0 — 코어 계약: BakedOntology·해시 v2·micro-USD·좌석 스펙 경로 (계획·결과, 2026-12-15)

- **목표**: 설계서 `docs/design/self-evolving-agent-league.md` v0.3의 P4-0을 구현한다. ① 카탈로그를
  교전 시작에 한 번 컴파일(`bake`)해 핫패스 온톨로지 조회를 0으로 만들고, ② 상태 해시 계약을 v2로
  올려 `ontology_hash`·`bake_hash`를 입력에 넣고 아티팩트에 카탈로그 원문을 남기며, ③ 비용 정밀도를
  micro-USD(1e-6)로 올리고, ④ 좌석 스펙이 허용 명령·상한·유효기간을 덮어쓰는 경로만 연다(기본값 불변).
  **좌석·프롬프트 동작 변화 0** — P4-1 이후의 계약 기반만 세운다.
- **건드릴 파일**: `core/bake.py`(신규)·`core/world.py`(baked·hash v2)·`core/orders.py`(baked)·
  `core/units.py`·`core/tick.py`·`core/snapshot.py`(좌석 스펙·baked)·`core/agents.py`(micro 예산)·
  `agents/rulebot.py`·`harness/{artifacts,replay,runner,scheduler,router,budget}.py`·
  `evals/{gate,matrix,metrics,report,runner}.py`·`server/ws.py`·`golden/*.json`·`SPEC.md`·`AGENTS.md`·
  `README.md`·`design/contract/smoke_test.py`·`evals/t2-gate.toml`·`tests/`.
- **테스트**: `tests/determinism/test_bake_guard.py`(I-11 — 카탈로그 봉인 후 1,000틱·판정 200건),
  `test_bake_contract.py`(bake 순수성·지문 민감도·테이블 정확성), `test_hash_contract_v2.py`(계약 v2),
  `tests/unit/test_snapshot_seat_spec.py`(K-4 오버라이드·기본값 불변), `test_harness_budget.py`
  (micro 정밀도·$0.14/M 0 접힘 방지), `test_harness_replay_player.py`(검증 순서 4단계·카탈로그 원문).
- **검증 명령**: `uv run pytest` → `uv run ruff check .` → `uv run ruff format --check .` →
  `uv run mypy --strict src` → `uv run lint-imports` → `uv run python scripts/verify_spec.py` →
  `uv run cg eval run --matrix evals/smoke.toml --out evals` → `cd web && npm run typecheck && npm run test`.
- **결과(2026-12-15)**: 331 tests / ruff 0 / mypy 0(48 files) / import 5 kept / verify_spec 21 checks /
  web tsc 0·vitest 32. 온톨로지 조회 522/틱 → **0**, `step()` 0.9025 → 0.8019 ms, `state_hash()`
  1.4628 → 1.2857 ms, 해시 입력 75,770 → 67,774 B. `golden/*`는 계약 v2로 1회 갱신(전후 해시는 PR #8 본문).
- **위험**: (1) 해시 기준선이 바뀐다 → 전후 해시를 PR 본문에 남기고, 동작 불변은
  `test_catalog_migration_preserved_behaviour`로 증명한다. (2) `baked`는 상태가 아니다 — 직렬화·해시에
  새면 `state_hash` 계약이 흐려진다(`SkipValidation` + `exclude=True` + 테스트). (3) `SkipValidation`은
  타입 검사를 건너뛰므로 호출 지점의 타입 주석이 유일한 방어다. (4) micro 단가로 바꾸면 기존 설정의
  `price_usd_milli_*`가 deprecated 경로를 탄다 — 환산 테스트로 고정한다. (5) milli 상한과 micro 상한이
  섞이면 판정 사유 문자열이 달라진다(`max_cost_usd_milli` vs `max_cost_usd_micro`) — 테스트로 고정.
