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
