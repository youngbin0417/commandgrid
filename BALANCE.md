# BALANCE.md — 밸런스 계수 변경 기록 (AGENTS §2 N-17)

모든 계수 변경은 이 파일에 근거·측정값과 함께 기록한다. 계수는 `src/commandgrid/core/balance.py`
(`BalanceProfile`)에 있고 시나리오 데이터가 이를 고정한다(`scenarios/east_coast.py` → `TUNED`).

## 2026-12-15 — Phase 1-A 1차 조정 (P1-8 게이트)

### 문제 (Phase 0 기준선)

룰봇 n=20 대결에서 **BLUE(공격군)가 2,961틱 만에 전멸(0 : 14,805)**, RED만 승리했다.
원인 분석:

1. **능선 방어 우위 과대** — 능선 엄폐 50% × 관측 1.5배로 방어자가 압도적.
2. **각개 도착** — 룰봇이 계곡 도로를 따라 부대별로 도착해 집중화력이 안 됨.
3. **재밍 → 통신 두절 → 마지막 태스크 돌진** — 근접 재밍(strength 850)이 BLUE 전역을 SEVERED로
   떨어뜨려 부대가 마지막 명령(돌진)을 계속 수행. 후퇴·재정렬 불가.
4. **전멸 시 무승부 처리** — 기존 P6는 점수 비교만 해서 전멸 승리가 RED 점수로만 기록됨.

### 변경 (baseline → tuned)

| 계수 | baseline | tuned | 의도 |
|---|---|---|---|
| `damage_divisor` | 1200 | **150** | 교전 시간 단축 — 소모전이 아니라 결판이 나도록 |
| `assault_bonus` / `assault_side` | (없음) | **3100 / BLUE** | 공격군 집중화력·화력조정 우위 (시나리오가 지정) |
| `cover_scale` | 1000 | **330** | 능선 엄폐 500 → 165. 방어 우위 완화 |
| `artillery_scale` | 1000 | **150** | RED 포병(지원사격 무제한 근접) 완화 |
| `morale_shock_scale` | 1000 | **145** | 화력 충격 완화 — 자력후퇴 도미노 완화 |
| `jam_scale` | 1000 | **300** | 근접 재밍 강도 완화(850 → 유효 255) |
| `ammo_gain_scale` | 1000 | 1000 | (탐색 결과 유의미하지 않아 기본 유지) |
| 시나리오: `seg-lz-b` capacity | 700 | **900** | BLUE MSR throughput 700 → 900 (SEVERED 문턱 200 대비 여유) |
| 시나리오: BLUE 편성 | 9개 부대 | **10개 부대** (+`BLU-INF-103` 3중대) | 상륙 공격군 1개 중대 증원 |
| 룰봇: 함포 운용 | 접촉 x≤7에서만 rounds=1 | H_HOUR 동안 항상 rounds=2 | 상륙 페이즈 함포 예산을 실제로 소모 |
| 엔진: 전멸 승리 | 점수만 비교 | **생존 측 승리** | 전멸 종료의 승자를 명확히 |
| 엔진: `Objective.ever_contested` | (없음) | 추가 | "점령 후 유지"만 목표 유지 승리 대상 |
| 엔진: `BalanceProfile` | (없음) | `WorldState.balance`로 상태 고정 | 계수가 해시·리플레이에 포함됨 |

### 측정 (`evals/balance.json`, `scripts/run_balance_gate.py`)

| 항목 | baseline | tuned |
|---|---|---|
| 룰봇 n=20 BLUE 승률 | **0.00** (전패, 2,961틱 전멸) | **0.50** (BLUE 10 : RED 10) |
| 평균 종료 틱 | 2,961 | 4,698 (약 7.8분) |
| 평균 생존 BLUE / RED | 0.0 / 9.0 | 3.5 / 1.5 |
| 게이트(승률 20~80%) | 실패 | **통과** |

탐색 과정(파라미터 스윕)에서 확인한 사실: 매치는 지금도 **교전 소모로 끝나는 매치**다(교착이 아님).
남은 한계와 후속 과제:

- 45분 완주(27,000틱)에는 못 미친다 — 평균 4,698틱에 전멸 종료. 교전 강도를 더 낮추면
  교착(시간 상한 도달)으로 가는데, 그 경우 룰봇 간 승패가 점수 누적으로 갈린다.
- `hold_victory` 필드는 엔진에 구현돼 있지만 현재 시나리오는 사용하지 않는다(`hold_victory=false`).
- 계수 탐색은 n=20 시드(7~26) 기준이다. 시드 수를 늘리면 경계값이 움직일 수 있다.

### 리플레이 호환성

계수가 `WorldState.balance`로 상태에 들어가므로 **모든 상태 해시가 바뀐다**. Phase 0 리플레이와는
비교 불가. `golden/hashes.json`을 새 기준선(600틱, 시드 7·11)으로 재생성했다.

### 재현

```bash
cd projects/commandgrid
uv run python scripts/run_balance_gate.py 20 27000   # evals/balance.json 재생성
uv run pytest tests/determinism                      # 골든 해시 회귀
```

## 2026-12-15 — core 메커니즘 수정 4건 (PR #5, `BalanceProfile` 계수 무변경)

계수(`BalanceProfile`)는 **손대지 않았다**(N-17: 계수 변경은 별도 PR). 그런데도 매치 결과가 움직인
이유는 규칙이 새로 켜졌기 때문이다: 출격한 소티가 상태에 들어가(전에는 들어가지 않았다) AEW 중계·
정찰 시야·연료·RTB가 실제로 돌고, 지상 `SAM`과 `CAP`이 적 소티를 격추·축출하며, 재밍·함포에
사거리가 생겼다. 규칙 상수(`JAM_RANGE` 6, `NAVAL_RANGE` 8, `SAM_*`·`CAP_*`)는 `units.py`·`air.py`에 있다.

| 항목 | 이전 (Phase 1-A 기준선) | 이번 (n=20, 시드 7~26, 27,000틱 상한) |
|---|---|---|
| 룰봇 BLUE 승률 | 0.50 (10 : 10) | **0.50 (10 : 10)** |
| 평균 종료 틱 | 4,698 | **6,018** (약 10분) |
| 평균 생존 BLUE / RED | 3.5 / 1.5 | 3.5 / 1.5 |
| 게이트(승률 20~80%) | 통과 | **통과** |

- 매치가 길어진 이유는 항공 손실·재밍/함포 거부가 붙어 지상 교전의 속도가 조금 늦춰졌기 때문이다.
  승률은 그대로 50%이고 좌석 편향도 유지된다(스왑 후 좌석별 승률 동일).
- 교전 확률·사거리를 바꾸면 이 표를 다시 측정해야 한다. 재현: `uv run python scripts/run_balance_gate.py 20 27000`.

### 리플레이 호환성

틱 규칙(P4b)과 상태(`sorties`)가 바뀌므로 **모든 상태 해시가 바뀐다**. `golden/hashes.json`을 새
기준선(600틱, 시드 7·11)으로, `evals/balance.json`·`evals/report.*`를 새 규칙으로 재생성했다.

## 2026-12-15 — 유닛·장비 온톨로지 카탈로그 전환 (PR #6, `BalanceProfile` 계수 무변경)

`BalanceProfile`은 **손대지 않았다**(N-17). 이번 변경은 값이 아니라 **값의 출처**를 옮긴 것이다:
`DIRECT_RANGE`·`SENSOR_RANGE`·`BASE_POWER`·`SPEED_PER_100_TICKS_MILLI`·`ARTILLERY_RANGE`·`JAM_RANGE`·
`NAVAL_RANGE`·`NAVAL_GUNLINE_X`·재머 반경/세기·야포 피해/탄약 소모가 `src/commandgrid/data/ontology.json`
(`OntologyCatalog`)으로 갔고, 값은 **한 개도 바뀌지 않았다**.

**동작 불변 증명.** 같은 시드·같은 600틱 룰봇 매치의 상태에서 `ontology` 필드만 빼고 정규화 JSON을
해시하면 **PR #5 시점의 골든 해시와 정확히 일치**한다(시드 7·11, 100틱 간격 6개 포함). 회귀 테스트:
`tests/determinism/test_hash_stability.py::test_catalog_migration_preserved_behaviour`.

| 항목 | PR #5 (코드 상수) | PR #6 (카탈로그) |
|---|---|---|
| 시드 7 최종 상태 해시(600틱) | `ec16bc256179721ef0cb3914` | `43c877dc2c2d4af39fb446cd` |
| 위 해시에서 카탈로그 제외 | — | `ec16bc256179721ef0cb3914` (동일) |
| 시드 11 최종 상태 해시 | `226e75ddc07622b527fdfb52` | `49a565be683192414044307a` |
| 위 해시에서 카탈로그 제외 | — | `226e75ddc07622b527fdfb52` (동일) |
| 룰봇 BLUE 승률(n=20) | 0.50 | 0.50 (동작 불변) — 재측정 명령: `make evals` |

**새 기계장치 — 공병 `MSR_REPAIR`.** 살아 있고 통신이 살아 있는 공병이 자기 진영 보급로 구간에서
2 sector 안에 있으면 차단 피해 회복이 `+20/틱` 빨라진다(기본 감소 1/틱 → 최대 21/틱). 지형 보정이
붙어 능선대에서는 효율 60%(+12/틱)다. **기준 시나리오의 차단 피해는 0으로 시작하고 어떤 규칙도
차단을 올리지 않으므로**(`add_interdiction`은 테스트·도구용) 매치 결과는 변하지 않는다 —
`tests/unit/test_ontology_rules.py::test_zero_interdiction_makes_repair_a_no_op`가 이를 고정한다.
차단을 올리는 규칙(적 포격 → MSR 차단)을 넣는 PR은 이 표를 다시 측정해야 한다.

### 리플레이 호환성

카탈로그(`OntologyCatalog`)가 `WorldState`에 들어가므로 **모든 상태 해시가 바뀐다**(의도된 계약 변경:
데이터가 바뀌면 해시가 바뀐다). 기준선을 두 파일로 나눠 재생성했다.

```bash
uv run python scripts/regen_golden.py     # golden/hashes.json + golden/ridge-defense.json
uv run pytest tests/determinism           # 골든 회귀
```
