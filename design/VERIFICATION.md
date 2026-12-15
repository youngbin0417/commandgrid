# CommandGrid Phase 0 — 계약 검증 기록

| 항목 | 값 |
|---|---|
| 날짜 | 2026-12-15 |
| 대상 | `SPEC.md` §4~§6 코드 블록, `design/contract/commandgrid/**` |
| 환경 | Python 3.12.16, pydantic 2.14.4, ruff 0.17.7, Linux x86_64 (4 cores) |
| 결과 | **스모크 20/20 통과**, 린트·포맷 오류 0, 문서 코드 = 실행 코드 |

---

## 1. 실행한 명령

```bash
cd projects/commandgrid
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python "pydantic>=2.9" ruff

# 1) 계약 스모크 (실행 사본)
PYTHONPATH=design/contract .venv/bin/python design/contract/smoke_test.py

# 2) 린트·포맷
.venv/bin/ruff check design/contract scripts/
.venv/bin/ruff format --check design/contract scripts/

# 3) 문서 코드 독립 검증 (SPEC.md에서 코드 블록 추출 → 재실행)
.venv/bin/python scripts/verify_spec.py
```

## 2. 결과

```text
20 checks passed
checks: protocol_version, sector_math, terrain_effects_and_shadow, order_json_roundtrip,
order_envelope_validation, order_validation_matrix, artillery_range_and_platform,
comms_model, supply_model, fog_of_war_redaction, snapshot_budget_and_cache_key,
rulebot_orders_valid_and_llm_free, human_override_lock, tick_determinism_600,
replay_from_order_log, tick_budget_p95_0.95ms, aew_loss_degrades_comms,
engagement_resolution, phase_transition_beachhead_to_inland, state_invariants
```

```text
OK   14 modules parsed, 15 blocks checked
OK   doc code == design/contract code
OK   20 checks passed
```

| 항목 | 측정값 |
|---|---|
| 틱 p95 (18부대, 600틱) | **0.95 ~ 1.04 ms** (실행 5회) |
| 600틱 결정성 | 같은 시드 동일 해시, 다른 시드 상이 |
| 리플레이 (300틱 명령 로그) | 최종 해시 일치 |
| 스냅샷 크기 | 5,291 bytes ≈ **1,322 토큰** / 접촉 9건 6,423 bytes ≈ 1,605 토큰 |
| 상태 JSON | 64,015 bytes |
| 룰봇 매치 완주 | 2,961틱에서 종료, wall **3.0 s** |

## 3. 관측된 기준 매치 (밸런스 미조정)

| 항목 | 값 |
|---|---|
| 시나리오 | `sc-east-coast-01`, seed 7·11 (동일 결과) |
| 종료 | 틱 **2,961** (약 5분), BLUE 전투부대 전멸 |
| 승자 | RED, 점수 **0 : 14,805** (고지 342, 2,961틱 점유) |
| 원인 | 계곡 도로로 돌진한 BLUE가 능선 방어 + EW 재밍(통신 두절)에 각개격파 |
| 해석 | 메커니즘(지형·MSR·재밍·AEW·목표)은 설계대로 작동. **계수 밸런스는 조정되지 않음** |

이 결과는 실패가 아니라 **Phase 1 밸런스 게이트(P1-8)** 의 입력이다. AGENTS §10.2에 따라 계수를 바꾸는 작업은 별도 PR(N-17)로 분리한다.

## 4. 검증하지 못한 것

- 120부대 규모의 틱 p95 (현재 18부대 측정)
- 실제 LLM 매치 (승률·지연·토큰) — Phase 2
- 웹 캔버스 렌더·입력 — Phase 1
- SAM/CAP 격추, 공병 MSR 복구, 목표 유지 승리 — Phase 1
- 45분 완주 (밸런스 조정 후 재측정)

## 5. 재현성 메모

- 스모크 테스트는 네트워크·LLM·벽시계를 쓰지 않는다.
- `verify_spec.py`는 `SPEC.md`의 ```python 블록을 `# file: src/commandgrid/...` 헤더로 식별해 `.verify/`에 재구성하고, `design/contract` 사본과 **바이트 비교**한 뒤, 그 패키지로 스모크 테스트를 다시 돌린다. 문서와 코드가 어긋나면 실패한다.
- `.verify/`와 `.venv/`는 커밋하지 않는다.
