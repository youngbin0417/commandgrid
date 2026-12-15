# core 메커니즘 수정 4건 — 소티·재머·함포·SAM/CAP (계획, 2026-12-15)

- **목표**: `core/`에서 확인된 실제 버그 1건(`SortieOrder`가 `world.sorties`에 안 들어감)과 미구현 계약
  3건(재밍 사거리, 함포 사거리·관측자, SAM 대공/CAP 요격)을 구현하고, 각각을 단위·통합 테스트로 고정한다.
  `golden/hashes.json`·`evals/balance.json`·`evals/report.*`는 새 규칙 기준으로 재생성한다.
- **건드릴 파일**: `core/units.py`(`JAM_RANGE`·`NAVAL_RANGE`·`sector_visible`), `core/air.py`(교전 상수·
  `sam_chances`·`sortie_hit`/`sortie_downed`), `core/orders.py`(`NO_OBSERVER`·사거리/관측자 검증·
  `OrderContext.terrain`), `core/tick.py`(소티 append·P4b 교전), `core/snapshot.py`(관측 함수 단일화),
  `harness/router.py`(terrain 전달), `agents/rulebot.py`·`agents/llm.py`(새 사거리 반영), `SPEC.md`,
  `BALANCE.md`, `golden/hashes.json`, `evals/*`, `tests/unit/test_core_mechanics.py`,
  `tests/integration/test_core_engagements.py`.
- **테스트**: 재밍 6 sector 경계(수락/거부), 함포 사거리·관측자 4종 거부 사유, `sector_visible` 지상 관측 일치,
  출격 소티가 AEW 중계·정찰 시야·연료·RTB를 움직이는지, SAM 격추/피격, SEAD 제압, CAP 요격·kills,
  CAP끼리 미교전, 교전 결정론.
- **검증 명령**: `make check` → `uv run python scripts/verify_spec.py` → `uv run lint-imports` →
  `uv run python scripts/run_balance_gate.py 20 27000` → `uv run cg eval run --matrix evals/smoke.toml`.
- **위험**: 교전·사거리 규칙이 상태를 바꾸므로 **모든 리플레이 해시가 바뀐다**(의도된 변경, PR 본문 기록).
  매치 길이가 늘어 P1-8 게이트(승률 20~80%)가 흔들릴 수 있어 n=20 재측정으로 확인한다.
  `BalanceProfile` 계수는 건드리지 않는다(N-17: 계수 변경은 별도 PR).
