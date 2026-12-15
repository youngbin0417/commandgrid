# Evals 리포트 - t0-smoke

> 증거 등급 **`[T0]`** · 프로토콜 v1 · 생성 2026-12-15T06:44:27+00:00 · 커밋 `f14811279e780c7ef7753a6aa16dece09dca1c9d`

## 1. 요약

| 항목 | 값 |
|---|---|
| 시나리오 | `sc-east-coast-01` |
| 시드 | 7-11 (n=5) |
| 틱 상한 | 27,000 |
| 상륙 국면(H_HOUR) | 시나리오 기본 |
| 진영 스왑 | 예 |
| 인간 트랙 | none+scripted |
| 배속 / 페이싱 | 0 / 100 ms |
| 실 모델 호출 | 아니오 |
| 예산 상한 / 지출 | - / 0.0000 USD |
| 매치 수 (실제 실행) | 20 |
| 벽시계 | 135.5 초 |

### 표준 비교표

| 에이전트 | 매치 | 승 | 무 | 패 | 승률 (Wilson 95%) | `order_validity` | 토큰 in | 캐시 히트 | 모델 지연 | 비용 (USD) |
|---|---|---|---|---|---|---|---|---|---|---|
| (자기 대전뿐) | - | - | - | - | 좌석 승률을 본다 | - | - | - | - | - |

## 2. 지표

### `rb-vs-rb` - `rulebot` vs `rulebot`

- n = 10 · 시드 7-11 · 스왑 예 · 인간 트랙 none
- 승: A 5 · B 5 · 무 0 · 좌석 BLUE 10 / RED 0
- **자기 대전** — A/B 승률 비교는 무의미하다. 좌석 BLUE 승률 1.00가 이 표의 값어치다(지형·선공 편향).

| 지표 | 값 | 정의 |
|---|---|---|
| 평균 종료 틱 | 5332.2 (min 4281, max 6908) | 매치가 끝난 틱 |
| `order_validity` | 0.613 (min 0.517) | 수락 / 발행 |
| `msr_uptime` BLUE / RED | 1.000 / 1.000 | 보급선 유지 틱 비율 |
| `comms_severing_events` | 217.6/매치 (합계 2176) | 두절 이벤트 수 |
| `comms_resilience` | - | 미측정(이벤트에 부대 ID 없음) |
| `friendly_fire_rate` | - | 미측정(엔진에 오사 피해 경로 없음) |
| 인간 명령 / `override_alignment` | 0 / - | 지원이 100틱 내 온 개입 비율 |
| `override_support_latency` p50 | - ms | 개입→지원 명령(매치별 p50의 평균) |
| `decision_latency_p95` | - ms | 관측→명령 도착 p95(진영 중 최악) |
| `model_latency_ms_avg` | - ms | 호출당 평균 |
| 토큰 in / out | 0 / 0 | 진영 합계 |
| `cache_hit_ratio` | 0.000 | cached / tokens_in |
| `cost_per_match` | 0.0000 USD / n=10 → 0.0000 USD/매치 | 단가표 기준 |
| 폐기 / 재시도 / 판단 타임아웃 | 0 / 0 / 0 | 스키마 위반·재요청·데드라인 초과 |

| 매치 | 시드 | A 좌석 | 승자 | 틱 | `order_validity` | 토큰 in | 비용 |
|---|---|---|---|---|---|---|---|
| `m-07-rb-vs-rb-b` | 7 | BLUE | rulebot | 4,284 | 0.676 | 0 | 0.0000 |
| `m-07-rb-vs-rb-r` | 7 | RED | rulebot | 4,284 | 0.676 | 0 | 0.0000 |
| `m-08-rb-vs-rb-b` | 8 | BLUE | rulebot | 6,908 | 0.517 | 0 | 0.0000 |
| `m-08-rb-vs-rb-r` | 8 | RED | rulebot | 6,908 | 0.517 | 0 | 0.0000 |
| `m-09-rb-vs-rb-b` | 9 | BLUE | rulebot | 4,287 | 0.676 | 0 | 0.0000 |
| `m-09-rb-vs-rb-r` | 9 | RED | rulebot | 4,287 | 0.676 | 0 | 0.0000 |
| `m-10-rb-vs-rb-b` | 10 | BLUE | rulebot | 6,901 | 0.518 | 0 | 0.0000 |
| `m-10-rb-vs-rb-r` | 10 | RED | rulebot | 6,901 | 0.518 | 0 | 0.0000 |
| `m-11-rb-vs-rb-b` | 11 | BLUE | rulebot | 4,281 | 0.676 | 0 | 0.0000 |
| `m-11-rb-vs-rb-r` | 11 | RED | rulebot | 4,281 | 0.676 | 0 | 0.0000 |

### `rb-vs-rb-human` - `rulebot` vs `rulebot`

- n = 10 · 시드 7-11 · 스왑 예 · 인간 트랙 scripted
- 승: A 5 · B 5 · 무 0 · 좌석 BLUE 6 / RED 4
- **자기 대전** — A/B 승률 비교는 무의미하다. 좌석 BLUE 승률 0.60가 이 표의 값어치다(지형·선공 편향).

| 지표 | 값 | 정의 |
|---|---|---|
| 평균 종료 틱 | 10049.6 (min 4799, max 27000) | 매치가 끝난 틱 |
| `order_validity` | 0.515 (min 0.184) | 수락 / 발행 |
| `msr_uptime` BLUE / RED | 1.000 / 1.000 | 보급선 유지 틱 비율 |
| `comms_severing_events` | 225.8/매치 (합계 2258) | 두절 이벤트 수 |
| `comms_resilience` | - | 미측정(이벤트에 부대 ID 없음) |
| `friendly_fire_rate` | - | 미측정(엔진에 오사 피해 경로 없음) |
| 인간 명령 / `override_alignment` | 20 / 1.000 | 지원이 100틱 내 온 개입 비율 |
| `override_support_latency` p50 | 3000.0 ms | 개입→지원 명령(매치별 p50의 평균) |
| `decision_latency_p95` | - ms | 관측→명령 도착 p95(진영 중 최악) |
| `model_latency_ms_avg` | - ms | 호출당 평균 |
| 토큰 in / out | 0 / 0 | 진영 합계 |
| `cache_hit_ratio` | 0.000 | cached / tokens_in |
| `cost_per_match` | 0.0000 USD / n=10 → 0.0000 USD/매치 | 단가표 기준 |
| 폐기 / 재시도 / 판단 타임아웃 | 0 / 0 / 0 | 스키마 위반·재요청·데드라인 초과 |

| 매치 | 시드 | A 좌석 | 승자 | 틱 | `order_validity` | 토큰 in | 비용 |
|---|---|---|---|---|---|---|---|
| `m-07-rb-vs-rb-human-b` | 7 | BLUE | rulebot | 4,799 | 0.652 | 0 | 0.0000 |
| `m-07-rb-vs-rb-human-r` | 7 | RED | rulebot | 4,799 | 0.652 | 0 | 0.0000 |
| `m-08-rb-vs-rb-human-b` | 8 | BLUE | rulebot | 27,000 | 0.184 | 0 | 0.0000 |
| `m-08-rb-vs-rb-human-r` | 8 | RED | rulebot | 27,000 | 0.184 | 0 | 0.0000 |
| `m-09-rb-vs-rb-human-b` | 9 | BLUE | rulebot | 4,799 | 0.652 | 0 | 0.0000 |
| `m-09-rb-vs-rb-human-r` | 9 | RED | rulebot | 4,799 | 0.652 | 0 | 0.0000 |
| `m-10-rb-vs-rb-human-b` | 10 | BLUE | rulebot | 8,851 | 0.436 | 0 | 0.0000 |
| `m-10-rb-vs-rb-human-r` | 10 | RED | rulebot | 8,851 | 0.436 | 0 | 0.0000 |
| `m-11-rb-vs-rb-human-b` | 11 | BLUE | rulebot | 4,799 | 0.652 | 0 | 0.0000 |
| `m-11-rb-vs-rb-human-r` | 11 | RED | rulebot | 4,799 | 0.652 | 0 | 0.0000 |

인간 트랙(대역):

- `m-07-rb-vs-rb-human-b` 틱 60 · BLU-INF-101 · ACCEPT (OK)
- `m-07-rb-vs-rb-human-b` 틱 900 · BLU-INF-101 · ACCEPT (OK)
- `m-07-rb-vs-rb-human-r` 틱 60 · BLU-INF-101 · ACCEPT (OK)
- `m-07-rb-vs-rb-human-r` 틱 900 · BLU-INF-101 · ACCEPT (OK)
- `m-08-rb-vs-rb-human-b` 틱 60 · BLU-INF-101 · ACCEPT (OK)
- `m-08-rb-vs-rb-human-b` 틱 900 · BLU-INF-101 · ACCEPT (OK)
- `m-08-rb-vs-rb-human-r` 틱 60 · BLU-INF-101 · ACCEPT (OK)
- `m-08-rb-vs-rb-human-r` 틱 900 · BLU-INF-101 · ACCEPT (OK)
- `m-09-rb-vs-rb-human-b` 틱 60 · BLU-INF-101 · ACCEPT (OK)
- `m-09-rb-vs-rb-human-b` 틱 900 · BLU-INF-101 · ACCEPT (OK)
- `m-09-rb-vs-rb-human-r` 틱 60 · BLU-INF-101 · ACCEPT (OK)
- `m-09-rb-vs-rb-human-r` 틱 900 · BLU-INF-101 · ACCEPT (OK)
- `m-10-rb-vs-rb-human-b` 틱 60 · BLU-INF-101 · ACCEPT (OK)
- `m-10-rb-vs-rb-human-b` 틱 900 · BLU-INF-101 · ACCEPT (OK)
- `m-10-rb-vs-rb-human-r` 틱 60 · BLU-INF-101 · ACCEPT (OK)
- `m-10-rb-vs-rb-human-r` 틱 900 · BLU-INF-101 · ACCEPT (OK)
- `m-11-rb-vs-rb-human-b` 틱 60 · BLU-INF-101 · ACCEPT (OK)
- `m-11-rb-vs-rb-human-b` 틱 900 · BLU-INF-101 · ACCEPT (OK)
- `m-11-rb-vs-rb-human-r` 틱 60 · BLU-INF-101 · ACCEPT (OK)
- `m-11-rb-vs-rb-human-r` 틱 900 · BLU-INF-101 · ACCEPT (OK)

## 3. 장면

- `m-07-rb-vs-rb-b` 틱 4283 · `OBJECTIVE_CHANGED` · match ended 5:0 (annihilation) → `uv run cg replay serve runs/m-07-rb-vs-rb-b`
- `m-07-rb-vs-rb-human-b` 틱 4798 · `OBJECTIVE_CHANGED` · match ended 5:0 (annihilation) → `uv run cg replay serve runs/m-07-rb-vs-rb-human-b`
- `m-07-rb-vs-rb-human-r` 틱 4798 · `OBJECTIVE_CHANGED` · match ended 5:0 (annihilation) → `uv run cg replay serve runs/m-07-rb-vs-rb-human-r`

## 4. 한계

- 이 리포트의 숫자는 **n·시드 범위·좌석 스왑·토큰**을 함께 읽어야 의미가 있다(AGENTS §6.1).
- 모델은 비결정적이다. 같은 시드에서도 호출 순서·지연이 달라 승률은 표본 오차를 갖는다.
- `comms_resilience` is null (not measured): COMMS_SEVERED events carry no unit id, so a severed segment cannot be counted per unit. `comms_severing_events` is reported instead.
- `friendly_fire_rate` is null (not measured): the engine has no friendly-fire damage path. 0% would describe the model's absence, not safety.
- 자기 대전(같은 에이전트 vs 자기 자신)은 표준 비교표에서 뺐다 — 승률 0.5는 측정값이 아니라 좌석 정의다. 대신 매치업 절의 **좌석 승률**을 읽는다(좌석 편향 기준선).
- 밸런스 게이트(P1-8)는 룰봇 n=20에서 통과했다(`evals/balance.json`). 이 스위트의 짧은 틱 상한은 상륙 국면을 압축하므로 27,000틱 경기와 같은 전투를 재현하지 않는다.

## 5. 재현

```bash
uv run cg eval run --matrix evals/smoke.toml --out evals
uv run cg eval compare --a <A> --b <B> --seeds <n> --ticks <T> --out <dir>
```
