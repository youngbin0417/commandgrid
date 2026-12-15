# PR #6 — 유닛·장비 온톨로지 카탈로그 전환

- **목표**: 병종·무기·능력·상성·제약을 `data/ontology.json` 카탈로그로 옮기고, `core/`의 하드코딩
  상수 조회를 `WorldState.ontology` 조회로 바꾼다. 카탈로그 해시를 상태에 넣어 결정론을 지키고,
  LLM 정적 prefix에 온톨로지 요약을 넣어 무효 명령을 줄인다. 두 번째 시나리오로 과적합을 깬다.
- **건드릴 파일**: `core/ontology.py`(신설), `scenarios/ontology.py`(신설, 로더),
  `scenarios/ridge_defense.py`(신설), `core/{units,orders,tick,snapshot,world}.py`,
  `agents/{llm,rulebot}.py`, `server/ws.py`, `scenarios/{__init__,east_coast}.py`,
  `harness/runner.py`(시나리오 등록), `data/ontology.json`(신설), SPEC/AGENTS/README/BALANCE.
- **테스트**: `tests/unit/test_ontology.py`(카탈로그 무결성·해시·능력 조회·데이터 드리프트),
  `tests/determinism/test_ontology_hash.py`(카탈로그 해시가 상태 해시에 반영),
  `tests/integration/test_second_scenario.py`(두 번째 시나리오 완주·결정론),
  `tests/unit/test_llm_adapter.py`(정적 prefix에 온톨로지 포함·불변), 기존 테스트 시그니처 갱신.
- **검증 명령**: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run mypy --strict src`, `uv run lint-imports`, `uv run python scripts/verify_spec.py`,
  `cd web && npm run typecheck && npm run test`.
- **위험**: ① 카탈로그가 상태에 들어가 해시가 전부 바뀐다 → `golden/hashes.json` 재생성(의도된 변경).
  ② 사거리·전투력 수치가 하나라도 어긋나면 밸런스가 흔들린다 → 기존 상수와의 등가 테스트로 고정.
  ③ `core/` 순수성: 데이터 로더는 `scenarios/`에만 둔다(N-4/N-5).
  ④ MSR_REPAIR는 새 기계 장치다 → 기본값에서 피해가 0이면 동작이 변하지 않음을 테스트로 확인.
