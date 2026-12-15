# 독립 에이전트 리그 · 부대 단위 편성 · 모멘트 라우팅 · 결정 단위 신용 — 설계 초안 **v0.2**

| 항목 | 값 |
|---|---|
| 문서 종류 | **설계 초안 v0.2(Draft)** — 구현 승인 대기. 코드·브랜치·커밋·PR 없음 |
| 개정 | 2026-12-15 v0.1 → **v0.2** (사용자 피드백 6항 반영: 부대 추상화·핫패스·해시 계약·토큰 상한·신용 할당·앵커 게이트) |
| 짝 문서 | [`SPEC.md`](../../SPEC.md)(제품·프로토콜 계약), [`AGENTS.md`](../../AGENTS.md)(규칙·경계), `projects/topoforge/SPEC.md` §5~§6(진화·아카이브 원리) |
| 대상 단계 | Phase 4 후보. Phase 1~3(엔진·어댑터·Evals) 완료 위에 얹는다 |
| 사용자 지시 | v0.1: "단일 모델 벤치마크가 아니라 **독립 에이전트끼리 전투하며 학습·자가성장**. 에이전트 내부 하네스 수정 + 모멘트마다 모델 라우팅." / v0.2: "**사람은 개개인보다 부대단위로 추상화**, **엔진 핫패스에서 온톨로지 조회 금지**, **결정론 해시 계약에 온톨로지 포함**, **프롬프트 토큰 폭발 방지**, 승패 말고 **결정 단위 텔레메트리로 신용 할당**, **자가수정 승격 게이트 + 고정 기준선**, 모델 비용(마이크로 단가) 동의, **부대장은 이제 의미 없지 않을까**" |
| 결정 필요 | §16 — **확정 8건(SD-1~SD-8)** 과 **남은 결정 9건(DQ-1~DQ-9)** 으로 정리 |

> **v0.2의 성격**: v0.1은 "리그를 어떻게 얹나"를 정했다. v0.2는 그 위에 **엔진·하네스·계약 쪽의 필수 수정**을 얹는다. 그래서 v0.1의 "코어 0줄" 주장은 **더 이상 성립하지 않는다**(§1.6). 코어를 건드리는 5건을 명시하고, 그 대가로 무엇을 얻는지(핫패스 0회 조회·해시 계약 명확화·좌석 중복 제거)를 수치로 적는다.

---

## 0. v0.2 변경 요약 — 6가지 피드백과 반영 위치

| # | 사용자 피드백 | v0.2의 결정 | 위치 | 한 줄 근거 |
|---|---|---|---|---|
| **F-1** | 부대 단위 추상화, 부대장(`BATTALION`) 역할 폐지/통합 | **좌석 = 부대(제대)**. `COMMANDER`+`BATTALION`+`SORTIE` 3중 구조 → **부대 좌석 1개/제대**(+ 레거시 옵트인). 호출 1,620 → **540회/진영(−67%)**, 비용 $0.676 → **$0.197/진영(−71%)** | §4 | 현행 시나리오는 **진영당 제대가 1개**인데 좌석은 3개다. 부대장 좌석은 같은 제대를 두 번 부른다 |
| **F-2** | `step()` 핫패스 온톨로지 조회 금지 | 매치 시작에 `BakedOntology`(정수 배열·플랫 스펙) 1회 컴파일, `WorldState`/`OrderContext`에 바인딩. `step()`은 정수 인덱스 참조만 | §5 | 실측 **온톨로지 조회 500회/틱**, 그중 `unit_type` 선형 탐색 216회/틱 |
| **F-3** | 결정론 해시 계약에 온톨로지 포함 | `ontology_hash`(+`bake_hash`)를 `state_hash()` 입력·`manifest.json`·`replay/hashes.json`·리플레이 검증에 **명문화**, `hash_contract_version=2` | §6 | 현행도 카탈로그가 해시에 들어가지만 **이름·계약·검증 순서가 문서화돼 있지 않고**, 구 아티팩트 재검증 경로가 없다 |
| **F-4** | 프롬프트 토큰 폭발 방지 | **하드 상한 2,200 토큰**(전 섹션 합). 섹션별 상한표 + 결정론적 압축 사다리 L0~L4 + 추정/실측 계측 | §7 | 실측 **2,505~2,676 토큰/호출**(온톨로지 342 + 공중 스냅샷 340 + payload 1,385) |
| **F-5** | 승패가 아니라 결정 단위 텔레메트리로 신용 할당 | `Decision`마다 **+150/+300틱 창**의 국지 델타(교환·목표·MSR·통신·유효성·여유)로 `credit_milli` 산출. 리플렉터·게이트의 **순위·근거**로 사용(가치함수 아님) | §9 | 승패 1비트 ÷ 360결정 = 결정당 0비트. 창 델타는 결정마다 수십 비트 |
| **F-6** | 고정 기준선(Anchor) 승격 게이트 + 마이크로 비용 | 앵커 2종 시즌 동결·paired 승률·held-out 시드·ASHA rung을 **확정 사항**으로 이동. 비용 축을 **`cost_usd_micro`(1e-6 USD)** 로 승격 | §10.6, §16.1 | milli 단가는 $1/M 미만 모델에서 **0으로 접힌다**(`PriceCard.cost_milli`) |

### 0.1 한 장 요약 (v0.2)

```text
v0.1:  [번들 A] vs [번들 B]   좌석 = COMMANDER + BATTALION + SORTIE (3중)
v0.2:  [번들] = 부대(제대)   좌석 = 부대 1개 (+ 필요 시 레거시 소티)
        사람도 개인이 아니라 부대 단위로 참가한다.

엔진 경계
   매치 시작(1회)                 매 틱(hot path)
   카탈로그 → bake() → BakedOntology ──▶ step(): 정수 인덱스 참조 (온톨로지 0회)
              │
              └→ ontology_hash / bake_hash → state_hash v2 · manifest · replay
```

### 0.2 주장 표 (v0.1 C-6~C-8 + v0.2 C-9~C-11)

| # | 주장 | 검증 등급 | 검증 방법 |
|---|---|---|---|
| **C-6** | 에이전트가 비교 단위다 — 같은 모델이라도 하네스·교리가 다르면 다른 참가자이고, 결과는 번들 지문과 함께 기록된다 | `[T0]` 구조 + `[T2]` 승률 | `manifest.json`의 `bundle` 블록, `league/…/table.md` |
| **C-7** | 모멘트 라우팅은 비용을 낮추고 승률을 지킨다 (항상 deep 대비 승률 −ε, 비용 −X%) | `[T2]` | 같은 번들·같은 시드에서 `fixed:deep` vs `deadline_first` 짝 비교 |
| **C-8** | 자가성장은 절대 강도를 올린다 — 동결 앵커 대비 세대 g+1 > g (자기 대전 승률은 증거가 아니다) | `[T2]` | 앵커 대비 paired 승률 + Wilson CI |
| **C-9** | **결정 단위 신용이 승패보다 먼저 원인을 짚는다.** 신용 하위 결정의 실패 분류 분포가 상위 결정과 유의하게 다르고, 신용을 근거로 낸 제안이 승패만 근거로 낸 제안보다 앵커 승률을 더 올린다 | `[T2]` | `credit.{SIDE}.jsonl` ↔ `failure_class` 교차표, 신용 근거 제안 vs 대조군 진화 2회 |
| **C-10** | **부대 단위 단일 좌석은 승률을 지키며 비용을 줄인다.** 3좌석 대비 앵커 승률 −2%p 이내, 결정당 비용 −55% 이상 | `[T2]` | 같은 번들·같은 시드 짝 비교(`seats=legacy3` vs `seats=formation`) |
| **C-11** | **2,200 토큰 상한은 성능을 깎지 않는다**(조건부) — 상한 없는 대조군 대비 승률 −2%p 이내 | `[T2]` 선택 | 상한 on/off 짝 비교. 실패하면 상한값을 올리는 것이 아니라 압축 규칙을 고친다 |

C-7·C-8·C-9·C-10·C-11은 **모델 호출 없이는 말할 수 없다**(AGENTS §6.1, N-15). 이 문서가 `[T0]`로 증명하는 것은 배관·산술·분류·게이트 로직·해시 계약까지다.

---

## 1. 현행 코드 대조 (2026-12-15 실측)

측정 조건: 이 워크스페이스 `projects/commandgrid`, `sc-east-coast-01` seed 7(유닛 19, 제대 2), `sc-ridge-defense-01` seed 7(유닛 20, 제대 2). 재현 명령은 부록 F.

> **용어 고정**: 이 문서에서 **유닛(unit)** 은 `BLU-INF-101` 같은 개별 부대, **부대(제대, formation)** 는 편성 단위(`BLU-FMN-01`)다. "부대 단위 편성"은 **제대 단위**를 뜻하고, "부대 좌석"은 제대 하나를 지휘하는 좌석이다.

### 1.1 요구 대 현행

| 요구 | 현행 | 근거(심볼) |
|---|---|---|
| 진영 = 독립 에이전트 번들 | 진영 = `AgentSpec`(adapter, model, …) 두 개 | `harness/runner.py` `AgentSpec`, `SideSpec` |
| 좌석 = 부대 | **`COMMANDER`+`BATTALION`+`SORTIE` 3좌석/진영**, 그런데 제대는 **1개**/진영 | `MatchRunner._build_slots`, `MatchRunner._formation_of` |
| 역할별 스코프 | `BATTALION` 슬롯만 `formation_id`를 받는다. 제대가 2개면 **첫 제대만** 지휘 | `_build_slots` → `_formation_of` |
| 역할별 허용 명령 | `COMMANDER` {sortie, naval_gunfire, attack, defend, support_fire} / `BATTALION` {move, attack, defend, support_fire, resupply, recon, jam, withdraw, hold} — **attack·defend·support_fire 중복** | `core/snapshot.py` `_role_orders` |
| 역할별 명령 상한 | COMMANDER 3 / BATTALION 8 / SORTIE 2 | `core/orders.py` `max_orders_for` |
| 모델 풀 + 모멘트 라우팅 | 어댑터 하나에 모델 하나. 라우팅 없음 | `OpenAICompatibleAdapter.__init__`, `LLMSettings` |
| 티어별 단가·예산 | 예산은 진영 단위(`AgentQuota`) + 매치 단일 `PriceCard`(milli) | `harness/budget.py`, `core/agents.py` |
| 데드라인 고려 선택 | `AgentSlot.deadline_ticks`는 `describe().max_latency_ms`에서 한 번 정해지고 고정 | `harness/scheduler.py` `AgentSlot.for_agent` |
| 결정별 관측 기록 | `Decision`(상태·지연)은 **집계로만** `metrics.json`에 남고 결정별 행은 아티팩트에 없다 | `harness/scheduler.py` `Decision`, `runner` |
| 매치 후 학습 | 없음. `cg eval compare`로 사람이 비교만 한다 | `evals/` |
| 내부 하네스 수정 | 없음. cadence·deadline은 `match.toml` 값 | `DEFAULT_CADENCES`, `DEFAULT_DEADLINES_MS` |
| 진영별 키 분리 | **이미 있다** — `CG_{SIDE}_LLM_*` → `CG_LLM_*` → `OPENAI_*` | `runner.side_env_names`, `_first_env` |

### 1.2 구조적 사실 A — 3중 호출 구조의 실체

```text
진영당 좌석:  COMMANDER(cadence 150) + BATTALION(cadence 30, 제대 1개 스코프) + SORTIE(cadence 50, 사령관 어댑터 재사용)
LLM 인스턴스: 2개 (사령관 어댑터가 SORTIE 좌석을 겸한다)
45분(27,000틱) 결정 수: 180 + 900 + 540 = 1,620 / 진영
```

세 가지가 동시에 일어난다.

1. **중복 지휘**: 허용 명령이 `attack`·`defend`·`support_fire`에서 겹친다. 사령관이 같은 유닛에 `attack`을, 부대장이 `move`를 같은 틱에 내면 **둘 다 수락**되고, 엔진은 유닛별 1틱 1태스크를 강제하지 않으므로 **나중에 적용된 명령이 이긴다**(`tick._apply_order`). 결정 수의 55%를 쓰는 부대장 좌석이 사령관의 명령을 덮어쓸 수 있다.
2. **제대 2개 이상에서 구조가 깨진다**: `_formation_of(side)`가 첫 제대만 돌려주므로 두 번째 제대는 부대장 좌석이 없다(사령관이 대신 명령하되 스코프 판정은 없다).
3. **항공은 별도 좌석**: 같은 제대를 보는 좌석들이 각각 3초·5초·15초마다 관측을 만든다. 프롬프트 prefix는 사실상 같고(4,520~4,533자) payload만 조금 다르다 — **같은 컨텍스트를 세 번 사는 구조**다.

### 1.3 구조적 사실 B — 핫패스에 온톨로지 조회 500회/틱

`step()` 한 틱에서 `OntologyCatalog` 조회 함수가 호출된 횟수(200틱 계측 평균):

| 호출 | 회/틱 | 비고 |
|---|---|---|
| `unit_type` | 216 | **선형 탐색**(`for unit in self.unit_types`) |
| `sensor_range` → `unit_type` | 180 | 시야 판정 0.87 µs/회, 교차 쌍 180쌍 → **0.157 ms/틱** |
| `weapon` | 32 | 선형 탐색 |
| `has_capability` | 21 | `unit_type` 경유 |
| `range_for` | 19 | `weapon_for`(선형) + `terrain_modifier`(선형) |
| `weapon_for` / `terrain_modifier` | 15 / 15 | 정렬 튜플 선형 탐색 |
| `effectiveness_for` | 2 | |
| **합** | **500** | 유닛 19개 기준 |

`step()` 0.741 ms/틱 중 시야 판정만 **0.157 ms(21%)** 이고, 이 비용은 **아군 × 적군**이라 유닛이 60개면 900쌍 → **0.78 ms/틱**으로 커진다. 선형 탐색을 dict로 바꾸는 즉석 실험은 0.741 → 0.714 ms(−3.6%)였다 — **단일 틱 이득은 작지만, 조회 수 자체가 유닛·카탈로그 크기에 비례해 늘어나는 구조**가 문제다. v0.2는 이 구조를 없앤다(§5).

### 1.4 구조적 사실 C — 프롬프트 2,505~2,676 토큰, 그중 온톨로지 342

| 구성 | east-coast | ridge-defense | 비중 |
|---|---|---|---|
| 정적 prefix(규칙·교리·스키마·예시 + 온톨로지) | 4,520자 ≈ **1,130 토큰** | 4,520자 ≈ 1,130 | 45% |
| ├ 온톨로지 요약 `catalog.brief()` | 1,371자 ≈ **342 토큰** | 동일 | **14%** |
| └ 규칙·교리·스키마·예시 | 3,149자 ≈ 787 토큰 | 동일 | 31% |
| 동적 payload(`snapshot.payload()`) | 5,541자 ≈ **1,385 토큰** | 4,899자 ≈ 1,225 | 55% |
| └ `air` 블록(공중 통제 셀 50개) | **1,359자 ≈ 340 토큰** | 소 | 14% |
| └ `own_units` 19~20행 | 2,554자 ≈ 638 토큰 | ~2,700자 | 26% |
| └ `intent` | 758자 ≈ 190 토큰 | 동일 | 8% |
| **합** | **≈ 2,515 토큰**(char/4) / 실측 **2,676**(SPEC §8.5) | ≈ 2,355 | |

SPEC §3.7의 예산은 2,500이다. **이미 예산을 넘겼고**, 여기에 플레이북(≤300)과 기억(≤200)을 더하면 3,100을 넘는다. F-4의 상한 2,200은 "지금 구조에 플레이북을 더" 달라는 것이 아니라 **압축한 뒤 더하라**는 뜻이다(§7).

### 1.5 구조적 사실 D — 해시·정밀도

| 사실 | 값 | 의미 |
|---|---|---|
| `state_hash()` 1회 | **1.14 ms** (model_dump 0.34 + JSON 0.49 + blake2b 0.08) | `step()` 1틱(0.74 ms)보다 **비싸다**. `HASH_INTERVAL_TICKS=100`이라 상각되지만 리플레이·스크러빙에서 드러난다 |
| canonical JSON 크기 | 72,804 B | 그중 **온톨로지 8,092 B(11.1%)** 를 매 해시마다 다시 직렬화 |
| 카탈로그 지문 | `catalog_hash` 32자 (`b467bace…`) | `manifest.json`의 `catalog_hash`, `static_context_id`에 이미 들어간다 |
| 비용 정밀도 | `PriceCard.usd_milli_per_1k_*`, `cost_milli = …//1000` | 입력 $0.14/M = 140 µUSD/1k → **0 milli**. fast 티어를 싼 모델로 두면 **비용 축이 0으로 접힌다** |
| 호출당 비용(2,676 in + 150 out, $0.14/$0.28 per M) | 375 + 42 = **417 µUSD** | 1,620결정 = **$0.676/진영**(45분), 평균 6,000틱 360결정 = **$0.150/진영** |

### 1.6 이 설계가 바꾸는 층 — v0.1의 "코어 0줄"은 폐기한다

| 층 | v0.1 주장 | **v0.2 실제** |
|---|---|---|
| `core/` | 0줄 | **5건, 모두 작고 국지적**(아래) |
| `scenarios/` | 0줄 | 0줄 (카탈로그·전장 데이터 불변) |
| `data/ontology.json` | 0줄 | 0줄 |
| 리플레이 | 영향 없음 | **`hash_contract_version=2`로 기준선 1회 갱신.** 구 아티팩트는 구 도구로만 검증 |

코어 변경 5건(전부 `P4-0` 계약 단계, 한 PR):

| # | 변경 | 왜 필요한가 | 파급 |
|---|---|---|---|
| **K-1** | `WorldState`에 `BakedOntology`(직렬화 제외) + `ontology_hash`·`bake_hash` 해시 입력 | F-2·F-3 | `golden/*.json` 재생성 1회 |
| **K-2** | `WorldState.state_hash()` 입력에서 카탈로그 객체를 빼고 `ontology_hash`로 대체 | F-3 | 해시 계약 v2 |
| **K-3** | `OrderContext.baked`(검증 경로도 정수 참조) | F-2 | 판정 함수 시그니처 유지, 내부만 변경 |
| **K-4** | `build_snapshot(..., allowed_orders=, max_orders=, valid_ticks=)` — 좌석 스펙이 명령 종류·상한·유효기간을 **덮어쓰는 경로**. 기본값은 오늘 값 그대로 | F-1 | 기본 동작 변경 0(P4-0), 부대 좌석만 11종·10개·20틱(P4-2) |
| **K-5** | `bake(catalog)` 메모이즈 + `bake_version` 상수 | F-2 | 결정론 유지(순수 함수) |

> **승인 필요**: K-1~K-5는 "계약 먼저"(N-16) 규칙에 따라 **P4-0에서 SPEC·AGENTS를 먼저 고치고** 구현한다. 기준선 갱신은 **한 번**이고, 갱신 전후 해시는 `BALANCE.md`와 같은 방식으로 기록한다. 이 승인 항목이 §16의 **DQ-2**다.

---

## 2. 용어와 불변식

### 2.1 용어 (v0.2 개정분 표시)

| 용어 | 정의 |
|---|---|
| **Bundle (번들)** | 참전 단위. `bundle.toml` + `playbook.md` + `memory.jsonl` + 세대 스냅샷. 진영 한 곳에 등록된다 |
| **Seat (좌석)** | 번들이 차지하는 **부대 자리**. **v0.2: 좌석 = 부대(제대) 1개.** `seat_id = {side}:{formation_id}`. 프로토콜 `role`은 `COMMANDER`를 쓰고 `formation_id`로 스코프한다(§4.1) |
| **Legacy seat (레거시 좌석)** | `BATTALION`·`SORTIE` 역할. **기본 미생성**, 번들이 명시적으로 켤 때만 생긴다(§4.5) |
| **Tier (티어)** | 모델 슬롯. `fast`(저지연) / `deep`(고추론). 모델·출력 상한·타임아웃을 갖는다 |
| **Moment (모멘트)** | 관측 1회. 라우터가 도는 단위 |
| **RouterContext** | 한 모멘트에서 라우터가 보는 정수 입력(§8.1) |
| **TierPlan** | 라우터의 출력 — 티어·타임아웃·출력 상한·에스컬레이션(§8.2) |
| **BakedOntology** | 카탈로그를 매치 시작에 **한 번** 컴파일한 고정 정수 테이블. 순수 함수 `bake(catalog)`의 결과(§5.2) |
| **ontology_hash** | 카탈로그 지문(blake2b 32자). 현행 `catalog_hash()`와 **같은 값**이고, v0.2부터 계약어로 승격한다 |
| **bake_hash** | 컴파일 결과의 지문(blake2b 16자). 같은 카탈로그라도 bake 코드가 바뀌면 달라진다 |
| **DecisionTrace** | 결정 1건의 텔레메트리 행(§9.2). `decision_seq`·좌석·티어·명령·판정·창 델타·신용 |
| **credit_milli** | 결정 1건의 국지 신용(‰, 정수). **가치함수가 아니라 순위·근거 신호**다(§9.4) |
| **Anchor (앵커)** | 한 시즌 동안 절대 변하지 않는 상대(룰봇·이전 챔피언). 자기 대전의 레드퀸 문제를 막는다 |
| **Gate (게이트)** | 후보 세대를 채택할지 정하는 짝 비교 절차(§10.6) |
| **prompt_budget** | 한 호출의 섹션별 토큰 추정과 절삭 이력(§7.4) |
| **bundle_hash** | `bundle.toml`+`playbook.md`+`memory.jsonl`+티어 모델 식별자의 blake2b. 세대를 식별한다 |

### 2.2 불변식

| # | 불변식 | 강제 수단 |
|---|---|---|
| I-1 | **코어는 번들을 모른다.** `core/`는 라우터·번들·티어를 import하지 않는다 | 기존 `lint-imports` 계약 그대로 |
| I-2 | **라우터는 순수 함수다.** `RouterContext` → `TierPlan`. 클록·난수·네트워크·환경변수 없음 | `agents.league.router` import 금지 계약 + 단위 테스트 |
| I-3 | **경기 중 프롬프트는 바이트 고정.** 플레이북·메모리는 매치 시작에 동결된다 | `agent_prefix_id` 매치 내 불변 검사 |
| I-4 | **경기 안의 기억은 상태다.** 틱·타임아웃·직전 명령은 프롬프트가 아니라 `RouterContext`로만 흐른다 | 라우터 입력 타입에 문자열 자유 필드 없음 |
| I-5 | **에이전트 상태는 세계 상태가 아니다.** 카운터·기억·지연 사전은 하네스/에이전트 메모리에만 있다 | 해시 등가 테스트(P4-1) |
| I-6 | **정보 격리.** 번들은 상대 번들 파일·상대 명령의 근거·상대 텔레메트리를 읽지 않는다. 리플렉터 입력은 **진영별 투영 파일**로만 준다(§10.2) | 경로 화이트리스트 + 투영 파일 테스트 |
| I-7 | **모든 소비는 계상된다.** 티어·좌석·진영 단위로 호출·토큰·비용·지연·폐기·재시도가 남는다 | `BudgetLedger` 스냅샷이 `metrics.json`에 실린다 |
| I-8 | **학습은 근거를 남긴다.** 근거 없는 패치는 생성하지 않는다 | `proposal.json`에 `evidence.rows > 0` |
| I-9 | **세대는 되돌릴 수 있다.** 승격은 포인터 교체이고 이전 세대 파일은 지우지 않는다 | `pointer.json` + `cg league rollback` |
| I-10 | **모의 성공 금지.** fixture 결과는 구조 증거(`[T0]`)일 뿐 성능이 아니다 | 리포트 헤더의 `provider_mode` 강제 |
| **I-11** | **핫패스는 카탈로그를 조회하지 않는다.** `step()`·판정 경로는 `BakedOntology`만 읽는다 | **bake 가드 테스트**(§5.4): 카탈로그 조회 메서드를 예외로 바꾼 뒤 1,000틱 완주 |
| **I-12** | **해시는 온톨로지를 포함한다.** `ontology_hash` 없는 상태 해시는 존재하지 않는다 | `hash_contract_version=2` 검사 + 리플레이 순서(§6.3) |
| **I-13** | **프롬프트는 상한을 넘겨 나가지 않는다.** 2,200 토큰을 넘으면 자르거나, 못 자르면 **호출하지 않는다**(`SKIPPED`) | 조립 시 하드 검사 + `prompt_budget.over_cap` |

---

## 3. 아키텍처

### 3.1 계층

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ evals/league/   시즌·테이블·리플렉터·게이트·아카이브   (분석·운영 계층)   │
│   season.py table.py reflector.py evolver.py gate.py archive.py credit.py │
└───────────────┬──────────────────────────────────────────▲───────────────┘
                │ 아티팩트 읽기 → 번들 자산 쓰기            │ 결과
┌───────────────▼──────────────────┐        ┌──────────────┴───────────────┐
│ harness/  (기존 + ledger·seat·    │───────▶│ agents/league/  (참전 구현)  │
│  prompt_budget·credit)            │ snapshot│  bundle.py router.py        │
│  클록·스케줄·라우팅·예산·아티팩트 │        │  playbook.py memory.py prompt│
└───────────────┬──────────────────┘        │  bundle_agent.py            │
                │                           └──────────────────────────────┘
┌───────────────▼──────────────────────────────────────────────────────────┐
│ core/  ids terrain units comms supply air orders intent snapshot world     │
│        ontology  +  **bake.py (신설: BakedOntology·bake())**               │
└──────────────────────────────────────────────────────────────────────────┘
```

의존 방향은 그대로다: `harness → agents(Protocol)`, `agents.league`는 `core`만, `evals.league`는 `harness`·`agents`·`core`. `core/bake.py`는 `core/ontology.py`만 읽는다(파일 I/O 없음, N-4/N-5).

### 3.2 모듈 지도

| 모듈 | 하는 일 | 하지 않는 일 |
|---|---|---|
| `core/bake.py` (신설) | `bake(OntologyCatalog) -> BakedOntology`, `bake_hash`, `bake_version`. 순수·메모이즈 | 파일 읽기, 네트워크 |
| `core/world.py` (수정) | `baked` 필드 전파, `state_hash()` v2 | 모델 선택 |
| `harness/seat.py` (신설) | 좌석 정의(`seat_id`, `formation_id`, cadence, deadline, 허용 명령·상한) | 세계 상태 접근 |
| `harness/scheduler.py` (확장) | 좌석별 due, `RouterContext` 조립, `Decision`에 `seat_id`·`decision_seq` 부여 | 모델 선택 자체 |
| `harness/credit.py` (신설) | 결정 창 열기/닫기, 국지 델타 → `credit_milli`, 진영별 투영 파일 | 학습 판단 |
| `harness/prompt_budget.py` (신설) | 섹션별 추정·상한 검사·압축 사다리 적용, `prompt_budget` 기록 | 모델 호출 |
| `harness/ledger.py` (신설) | `(side, seat, tier)` 예산 원장 + 진영 롤업, micro 정밀도 | 정책 판단 |
| `agents/league/router.py` | `RouterContext` → `TierPlan` (순수) | 클록·환경변수·로그 I/O |
| `agents/league/prompt.py` | 정적 prefix 조립(규칙+온톨로지 요약+플레이북+기억), 예산 준수 | 경기 중 재조립 |
| `agents/league/bundle_agent.py` | `AsyncAgentAdapter` 구현. 티어별 전송·재시도·에스컬레이션·소비 보고 | 세계 상태 접근 |
| `evals/league/credit.py` | `credit.jsonl` 집계·교차표·보고 | 신용 재계산(그건 하네스) |
| `evals/league/reflector.py` | 진영별 아티팩트 → 실패 분류 → 신용 근거 제안 | 번들 직접 수정(제안만) |
| `evals/league/gate.py` | 앵커 짝 비교·held-out·채택 판정 | 시뮬레이션 계산 |

### 3.3 한 모멘트의 흐름 (v0.2)

```text
tick t, 좌석 due
  │
  ├─ harness: build_snapshot(world, side, role="COMMANDER", formation_id=부대)
  ├─ harness: prompt_budget.assemble(prefix_frozen, payload) → 섹션 추정·절삭(L0~L3)
  ├─ harness: RouterContext 조립 (실효 데드라인 = 좌석 데드라인, §4.3)
  ├─ agents : router.plan(ctx) → TierPlan                (순수)
  ├─ agents : transport.call(plan, messages)  → text, usage, latency
  ├─ agents : parse_orders() → list[Order]               (기존 로직 재사용)
  ├─ harness: 좌석 스코프 검사(다른 제대 부대 → SCOPE_VIOLATION)
  ├─ harness: ledger.charge(micro); routing.jsonl append
  ├─ harness: OrderRouter.route() → 판정·정렬; orders.jsonl append (기존)
  └─ harness: credit.open(decision, t, t+150, t+300); 만기 창 닫기 → credit.{SIDE}.jsonl
```

핵심: **명령 판정 계약은 한 글자도 바뀌지 않는다.** 명령은 여전히 `parse_order` → `validate_order`를 지나고, 거부 사유는 여전히 `RejectReason` 16종이다(좌석 스코프 위반은 기존 `SCOPE_VIOLATION`을 쓴다).

### 3.4 왜 라우터는 `agents/`, bake는 `core/`인가

- **모델 선택은 세계의 규칙이 아니다.** 같은 상태에서도 어떤 모델을 부를지는 참가자의 전략이다. 그래서 `agents/league/router.py`이고 **순수 함수**로 제한한다(I-2).
- **bake는 세계의 물리다.** 사거리·전투력·기동은 엔진 판정 값이므로 `core/`에 있고, `state_hash`가 그 지문을 포함한다. `core/bake.py`가 파일 I/O를 하지 않으므로 N-4/N-5가 유지된다.

---

## 4. 부대 단위 편성 (F-1)

### 4.1 좌석 모델 재정의

```text
v0.1: 좌석 = {COMMANDER, BATTALION(제대 1), SORTIE}       — 진영당 3개, LLM 인스턴스 2개
v0.2: 좌석 = {FORMATION(제대 n)} ∪ {SORTIE(옵트인)}      — 진영당 제대 수 + α
```

| 항목 | v0.2 정의 |
|---|---|
| 좌석 식별자 | `seat_id = "{SIDE}:{formation_id}"` (예: `BLUE:BLU-FMN-01`) |
| 프로토콜 `role` | **`COMMANDER`** 유지. `formation_id`가 채워져 부대 스코프를 만든다 (기존 리터럴을 늘리지 않는다 — 리플레이·웹·인간 API 호환) |
| 관측 범위 | `build_snapshot(..., role="COMMANDER", formation_id=부대)` → `own_units`가 그 제대로 필터된다(이미 되는 경로) |
| 허용 명령 | 좌석 스펙이 정한다. 기본 11종 합집합: move, attack, defend, support_fire, resupply, recon, jam, withdraw, hold + sortie, naval_gunfire (attack·defend·support_fire는 양쪽에 있던 중복분). `_role_orders()`의 역할별 기본값은 레거시 좌석용으로 그대로 남는다(§K-4) |
| 명령 상한 | `max_orders = 10` (기본, 번들이 6~12에서 조정) |
| cadence | **50틱(5초) 기본** (프리셋 30/50/75, §4.3) |
| 데드라인 | **2,000 ms = 20틱**, 스냅샷 유효기간도 20틱 → **명목 = 실효** |
| 스코프 판정 | 하네스가 `Decision.formation_id`로 검사: 다른 제대 부대에 대한 명령 → `SCOPE_VIOLATION`(기존 사유 재사용) |
| 봉투 | `issuer="COMMANDER"`, `formation_id`를 관측 값으로 채운다(§4.6 코드 1줄) |

`COMMANDER` 리터럴을 유지하는 이유: `Role`을 늘리면 스냅샷 `protocol_version`·`AgentDescriptor.protocol_version`(둘 다 `Literal[1]`)까지 올려야 하고, 기존 리플레이·웹 라벨·인간 API가 전부 따라온다. **의미는 "부대 지휘관"으로 재정의하고, 이름은 호환을 위해 남긴다.** 좌석의 정체는 `seat_id`가 정한다.

### 4.2 좌석 하나가 하는 일

| 이전 | 이후 |
|---|---|
| 사령관: `attack/defend/support_fire/sortie/naval` 3개, 15초마다 | 부대 좌석: 11종 10개, 5초마다 |
| 부대장: `move/recon/jam/resupply/…` 8개, 3초마다, 첫 제대만 | (폐지) |
| 소티: `sortie` 2개, 5초마다, 사령관 어댑터 재사용 | 같은 좌석이 `sortie`를 함께 낸다 |
| 같은 유닛에 두 좌석이 상충 명령 가능 | 좌석 1개 → **원천 제거** |
| 제대 2개 이상에서 두 번째 제대 지휘자 없음 | **제대 수만큼 좌석** |

> **왜 5초인가.** 이전 3좌석의 명령 **상한**은 45분에 `180×3 + 900×8 + 540×2 = 8,820`/진영이지만, 실제로는 관측마다 상한을 다 채우지 않는다. 새 좌석의 상한은 `540×10 = 5,400`/진영이다. 즉 **상한은 낮아지고, 대신 한 좌석이 제대 전체를 보므로 상충·중복 명령이 사라진다.** 반응 주기는 3초 → 5초로 느려지므로, 즉응이 필요한 번들은 `cadence=30` 프리셋을 쓴다(§4.3). 상한을 10으로 두는 이유는 유닛 19개를 두 관측(10초) 안에 한 번씩 덮기 위해서다.

### 4.3 호출량·비용·지연 재계산

호출당 비용은 v0.2 상한 프롬프트(2,200 in) + 출력 200 토큰, 단가 $0.14/M·$0.28/M 기준 `2,200×140/1000 + 200×280/1000 = 308 + 56 = 364 µUSD`.

| 프리셋 | cadence | 결정/진영(45분) | 결정/진영(평균 6,000틱) | v0.1 대비 호출 | 비용/진영(45분) | 비용/매치(평균) |
|---|---|---|---|---|---|---|
| P-속도 | 30 | 900 | 200 | −44% | $0.328 | $0.146 |
| **P-기본** | **50** | **540** | **120** | **−67%** | **$0.197** | **$0.087** |
| P-절약 | 75 | 360 | 80 | −78% | $0.131 | $0.058 |
| (v0.1 3좌석) | 150/30/50 | 1,620 | 360 | — | $0.676 | $0.300 |

지연 비교:

| 항목 | v0.1 | v0.2 P-기본 | 판정 |
|---|---|---|---|
| 관측 주기 | 사령관 15초 / 부대장 3초 / 소티 5초 | **5초** | 부대장보다 느리고 사령관보다 빠르다 |
| 명목 데드라인 | 부대장 1,500 ms | **2,000 ms** | |
| 실효 데드라인 | 부대장 **1,000 ms**(§1.2의 불일치) | **2,000 ms (명목=실효)** | v0.1의 DQ-5(데드라인 정합)가 소멸한다 |
| 한 관측의 명령 상한 | 3+8+2 | **10** | |
| 상충 명령 | 가능 | **불가** | |
| 제대 2개 이상 | 구조 결함 | 정상 | |

> **v0.2 계약**: 스냅샷 유효기간은 역할 상수가 아니라 **좌석 데드라인**에서 온다(`valid_until_tick = tick + ceil(deadline_ms/100)`). 그래서 "명목 1,500 / 실효 1,000" 같은 어긋남이 구조적으로 생길 수 없다. 라우터는 이 실효값 하나만 본다.

### 4.4 사람도 부대 단위로

- 참가 단위 = **부대(제대)**. 사람이 조종하는 부대도 리그 표에 **부대 하나**로 오른다(개인별 아님). 표의 행은 `{side, formation_id, 참가자 종류(bundle|human|rulebot), 세대}`다.
- 인간 개입의 원자 단위는 여전히 **유닛**이다(`human_locks`는 `unit_id` 단위, `HUMAN_LOCK` 판정 유지). 다만 **통계·학습 단위는 제대**로 묶는다: 사람이 조종한 제대의 결정은 `credit.{SIDE}.jsonl`에 `seat=human:BLU-FMN-01`로 남고, 학습 대상 번들과 섞이지 않는다(§9.5).
- AI-AI와 인간 개입 트랙을 섞지 않는 규칙(SPEC §8.5 규칙 6)은 그대로다.

### 4.5 `BATTALION`·`SORTIE` 좌석의 운명

| 역할 | v0.2 기본 | 켜는 법 | 용도 |
|---|---|---|---|
| `BATTALION` | **폐지(미생성)** | `bundle.toml [legacy] seats = ["BATTALION"]` | v0.1 비교군·회귀 대조. 제대 스코프는 그대로 동작 |
| `SORTIE` | **폐지(미생성)** | 같은 옵션 | 항공 전담 좌석이 필요한 실험 |
| `COMMANDER` | **부대 좌석으로 사용** | 기본 | |

레거시 좌석을 켜면 좌석별 `max_orders`·cadence를 **번들이 덮어쓴다**(코어 상수의 변경이 레거시 동작을 바꾸지 않게).

### 4.6 이행 — 기존 매치·리플레이·웹 영향

| 대상 | 영향 | 조치 |
|---|---|---|
| 기존 `runs/` 아티팩트 | 해시 계약 v2로 **재검증 불가** | 구 도구로만 검증. 신규 매치부터 v2 |
| `golden/*.json` | 해시 1회 변경 | P4-0에서 재생성 + 기록 |
| 웹 리플레이 | 좌석 라벨 3종 → 부대 라벨 | `manifest.agents[].seat_id` 추가, `role`은 유지 |
| `match.toml`의 `battalion = {...}` | 기본 무시(경고 1줄) | 문서화. 명시적 `[legacy]`만 유효 |
| `agents/llm.py` 봉투 | `formation_id`를 `role=="BATTALION"` 조건이 아니라 `snapshot.formation_id`로 채운다 | **1줄 변경** |

---

## 5. BakedOntology — 핫패스 온톨로지 0 (F-2)

### 5.1 왜 필요한가

§1.3의 측정이 근거다. 조회 500회/틱, 시야 판정이 틱의 21%, 선형 탐색이 유닛·카탈로그 크기에 비례한다. 목표는 **"`step()`에서 `OntologyCatalog`를 만지지 않는다"** 이고, 그 목표는 성능보다 **계약**에 가깝다: 카탈로그는 데이터이고 엔진은 그 데이터가 **매치 시작에 한 번 해석된 결과**만 읽는다. 그러면 (a) 카탈로그 변경이 항상 bake 단계에서 검증되고, (b) 리플레이가 카탈로그 원문에 의존하지 않고 해시로 동일성을 확인하며(§6.5), (c) `step()`의 비용이 카탈로그 크기와 무관해진다.

### 5.2 컴파일 산출물

`bake(catalog) -> BakedOntology` (frozen, 순수, 메모이즈):

| 테이블 | 타입 | 크기 | 대체하는 현행 호출 |
|---|---|---|---|
| `ontology_hash` | `str[32]` | 1 | `catalog_hash()` |
| `bake_hash` | `str[16]` | 1 | (신규) |
| `unit_index` | `{UnitKind: 0..8}` | 9 | `unit_type` 선형 탐색 |
| `capability_index` | `{Capability: 0..10}` | 11 | `capability` |
| `band_index` | `{Band: 0..2}` | 3 | 지형대 인덱스 |
| `sensor_range` | `array[9]` | 9 | `sensor_range()` 180회/틱 |
| `base_power` | `array[9]` | 9 | `unit_power` |
| `speed_milli` | `array[9]` | 9 | `march_speed` |
| `capability_mask` | `array[9]` (비트) | 9 | `has_capability` |
| `order_kind_mask` | `array[9]` (비트) | 9 | `order_kinds_for` |
| `range` | `array[9][11][3]` | 297 | `range_for`(사거리·재밍·MSR) |
| `effectiveness` | `array[9][11][3]` | 297 | `effectiveness_for` |
| `ammo_cost` / `damage` | `array[9][11]` | 99+99 | `ammo_cost_for`·`damage_for` |
| `weapon_index` | `array[9]` | 9 | `weapon_for`(주 무기 = 최장 사거리, bake 시 확정) |
| `naval` | `{range, damage, gunline_x}` | 3 | `naval_*` |
| `msr_repair` | `{bonus_per_tick, radius}` | 2 | `repair_bonus` |
| `jamming` | `{radius, strength}` | 2 | 재밍 집행 |

총 약 **900 정수** — 매치당 한 번(수십 µs) 만들고, 틱마다 참조만 한다. 조회 비용은 `range[kind][cap][band]`(리스트 인덱싱)로 **O(1)** 이고, 사거리 0은 "능력 없음"이라는 기존 의미를 그대로 유지한다.

### 5.3 바인딩과 전파

```text
시나리오 로드 (1회)          world = WorldState(..., ontology=CATALOG, baked=bake(CATALOG))
step(world, orders)          new_world = world.model_copy(update={...}, baked=world.baked)   ← 재사용, 재계산 없음
OrderContext                 order_context(world, side) → OrderContext(baked=world.baked, ...)
프롬프트                      snapshot.ontology.brief()  ← 경계 밖(어댑터)만 원문 카탈로그를 본다
```

- `baked`는 `Field(exclude=True, repr=False)` — 직렬화·해시 대상이 아니다(해시는 `ontology_hash`·`bake_hash`로 포함, §6).
- `bake()`는 **메모이즈**한다(`ontology_hash` 키, append-only). 결과가 불변이고 카탈로그의 순수 함수이므로 결정론에 영향이 없다.
- `WorldState`가 `baked=None`으로 만들어지면 `model_validator`가 `bake(ontology)`로 채운다 — **기존 테스트·시나리오 팩토리를 고치지 않아도 된다**(계약 변경 최소화).

### 5.4 금지 규칙과 강제

| 규칙 | 강제 |
|---|---|
| `core/tick.py`·`core/units.py`·`core/orders.py`·`core/snapshot.py`에서 `OntologyCatalog` 조회 메서드 호출 금지 | **bake 가드 테스트**: `WorldState` 생성 뒤 `OntologyCatalog`의 조회 메서드 19개를 전부 `raise BakeViolation`으로 바꾸고 **1,000틱 `step()` + 명령 판정 200건**을 돌린다. 하나라도 걸리면 실패 |
| `world.ontology` 접근은 경계(프롬프트·웹·시나리오·테스트)에서만 | `grep` 기반 테스트(허용 경로 화이트리스트: `agents/`, `server/`, `scenarios/`, `core/world.py` 생성자, `tests/`) |
| bake 결과는 카탈로그의 순수 함수 | `bake_hash` 재계산 테스트 + 같은 카탈로그 두 번 bake → 같은 객체/같은 해시 |
| 카탈로그 1필드 변경 → 다른 `bake_hash` | 골든 테스트(사거리 1 변경, 병종 1 변경, 지형 보정 1 변경) |

> 가드 테스트가 이 절의 핵심이다. "조회하지 않는다"는 리뷰로 지킬 수 없고, **카탈로그를 못 쓰게 만든 채로 완주**해야 증명된다.

### 5.5 성능 예산과 실측 계획

| 측정 | v0.1 | v0.2 목표 | 검증 |
|---|---|---|---|
| 온톨로지 조회/틱 | 500 | **0** | 호출 카운터(계측 래퍼) — 0이어야 통과 |
| `step()` 평균 | 0.741 ms (유닛 19) | ≤ 0.72 ms | `pytest-benchmark` 3회 중앙값 |
| 시야 판정 | 0.157 ms/틱 | ≤ 0.10 ms | 동일 |
| `state_hash()` | 1.14 ms | ≤ 1.02 ms | payload 11.1% 감소분 |
| 유닛 60개 시나리오(신규) | 추정 2.4 ms | ≤ 1.6 ms | P4-2 후반 측정 |

유닛 수가 늘수록 격차가 커지는 것이 이 변경의 요점이다. 유닛 19개에서 이득이 4%에 그친다는 사실을 **숨기지 않는다**: 이 변경의 값어치는 단일 틱 속도가 아니라 **계약(카탈로그 불변·해시 명확·확장성)** 이다.

### 5.6 카탈로그가 바뀌면

1. `data/ontology.json` 변경은 **밸런스 변경**이다(N-17) → 별도 PR + `BALANCE.md` + `evals/balance.json` 재측정.
2. `ontology_hash`가 바뀌므로 `state_hash`·`static_context_id`·프롬프트 prefix가 전부 바뀐다(의도).
3. `golden/*.json` 재생성. 기존 아티팩트는 §6.5의 **카탈로그 스냅샷**으로 자기 카탈로그를 들고 있으므로 재검증된다.

---

## 6. 해시 계약 v2 — 온톨로지를 계약에 넣는다 (F-3)

### 6.1 입력

```text
state_hash_v2(world) = blake2b_12( canonical_json(
    world.model_dump(mode="json", exclude={"ontology", "baked"})
    + {"ontology_hash": H, "bake_hash": B, "hash_contract_version": 2}
))
```

- `H = catalog.catalog_hash()` (32자) — 현행과 같은 값, **이름만 계약어로 승격**.
- `B = bake_hash(catalog)` (16자).
- 카탈로그 객체를 dump에서 빼는 이유: 매 해시마다 8,092 B(11.1%)를 다시 직렬화하고 있었고, 그 내용은 `H`가 이미 128비트로 요약한다. **동일성 강도는 유지되고 payload만 줄어든다.**
- `hash_contract_version = 2`는 "이 해시는 온톨로지 지문을 포함한다"는 선언이다. 값이 다른 아티팩트와 섞이면 검증기가 **다른 사유로** 거부한다.

### 6.2 명문화하는 것 (v0.1에 없던 계약)

| # | 계약 | 위치 |
|---|---|---|
| H-1 | `state_hash()`는 **항상** `ontology_hash`를 입력에 포함한다 | SPEC §4.2·§7.4 |
| H-2 | `manifest.json`에 `ontology_hash`, `ontology_bake_hash`, `ontology_bake_version`, `hash_contract_version`을 쓴다. 기존 `catalog_hash`는 **같은 값의 deprecated alias**로 유지(도구 호환) | SPEC §7.4 |
| H-3 | `replay/hashes.json` 헤더에 `ontology_hash`·`hash_contract_version`을 쓴다 | SPEC §7.4 |
| H-4 | `verify_replay()`는 **순서대로** 검사한다: ① 계약 버전 ② `ontology_hash` ③ `bake_hash` ④ 상태 해시 체인. 각 불일치는 **다른 사유 문자열**로 보고한다 | SPEC §7.4 |
| H-5 | 매치 아티팩트는 **사용한 카탈로그 원문**(`runs/{id}/ontology.json`, 약 10 KB)을 저장한다. 리플레이는 이 파일로 세계를 재구성하고 `ontology_hash`로 대조한다 | SPEC §7.4 (신설) |
| H-6 | `League`의 `bundle_hash`·`agent_prefix_id`도 `ontology_hash`를 포함한다(카탈로그가 다르면 같은 세대로 보지 않는다) | SPEC §6.9 |

### 6.3 리플레이 검증 순서 (실패 사유가 곧 진단)

```text
verify_replay(store):
  1  manifest.hash_contract_version != 2            → "hash contract version mismatch"   (구 아티팩트)
  2  recorded.ontology_hash != catalog_hash(artifact ontology.json)
                                                    → "ontology_hash mismatch"            (데이터가 다르다)
  3  recorded.ontology_bake_hash != bake_hash(catalog)
                                                    → "bake mismatch"                     (bake 코드가 다르다)
  4  해시 체인 불일치                                → "state hash mismatch"               (엔진이 다르다)
```

이 순서가 v0.2의 실질 이득이다. 지금은 카탈로그가 바뀌면 "해시 불일치"로만 보이고, **bake 버그는 카탈로그가 같아도 잡히지 않는다**. v0.2는 원인을 세 갈래로 분리해 말한다.

### 6.4 기준선 갱신·구 아티팩트

| 대상 | 조치 |
|---|---|
| `golden/hashes.json`, `golden/ridge-defense.json` | P4-0에서 재생성. **갱신 전후 해시를 PR 본문에 남긴다** |
| 기존 `runs/` | 재검증 불가(`hash contract version mismatch`). 웹 리플레이 열람은 유지(스크러빙은 해시 없이 동작) |
| `evals/report.*` | 재측정. `[T0]` 스위트가 새 해시로 통과해야 P4-0 완료 |

### 6.5 왜 카탈로그 스냅샷을 아티팩트에 넣는가

지금 리플레이는 `MatchConfig.to_world()`로 세계를 **코드에서** 다시 만든다. 그래서 `data/ontology.json`이 바뀌면 과거 매치가 **영원히 검증 불가**가 된다(현행 `ontology catalog mismatch`). 10 KB짜리 카탈로그 원문을 아티팩트에 넣으면:

- 과거 매치가 자기 카탈로그로 재생된다 — 리플레이 계약이 **자기완결**이 된다.
- `ontology_hash`가 "선언"이 아니라 **검증 대상**이 된다(원문 → 해시 → 대조).
- 카탈로그 원문에 적 텍스트·시크릿이 없으므로(데이터 계층) N-12와 충돌하지 않는다.

---

## 7. 프롬프트 하드 상한 2,200 (F-4)

### 7.1 예산표 (전 섹션 합 ≤ 2,200 토큰, char/4 추정 기준)

| 섹션 | 상한(토큰) | v0.1 실측 | 내용 | 상한을 넘으면 |
|---|---|---|---|---|
| `SYSTEM`(규칙·교리·스키마·예시) | **690** | 787 | 고정 | 번들 로드 거부(G-1) |
| `SCENARIO`(시나리오 브리핑) | **55** | 45 | 고정 | 번들 로드 거부 |
| `ONTOLOGY`(baked 요약) | **165** | 342 | 고정(카탈로그 파생) | 로드 거부 → 카탈로그 요약 생성기 수정 |
| `PLAYBOOK`(교리) | **250** | 0 | 고정 | 로드 거부(+20% 룰과 별개 상한) |
| `MEMORY`(교훈) | **120** | 0 | 고정 | 오래된 줄 삭제(R-4) |
| `SNAPSHOT`(동적 payload) | **900** | 1,385 | 런타임 | 압축 사다리 L1~L3 |
| **합** | **2,200** | 2,505~2,525 | | 넘으면 **호출하지 않는다**(L4) |

### 7.2 섹션별 계약

- **고정 섹션(prefix)은 매치 시작에 바이트로 동결**하고 상한을 **로드 시** 검사한다(I-3). 경기 중에 자르면 캐시 키가 흔들리고 결정이 비재현이 된다.
- **동적 섹션(payload)은 매 관측 조립**하되, 조립은 `world`의 순수 함수다(같은 세계 → 같은 바이트). 절삭도 결정론적이다.
- 추정은 `ceil(utf8_bytes / 4)`로 한다. 실측과의 괴리는 §7.4에서 감시한다.

### 7.3 압축 사다리 (측정된 절감, 위에서부터 적용)

| 단계 | 규칙 | 절감(측정/추정) | 왜 안전한가 |
|---|---|---|---|
| **L0** | bake 시 고정 섹션 검사(온톨로지 요약 재작성) | 온톨로지 342 → **≈165**(−177) | 중복 정보 제거(상성 목록은 baked 테이블의 요약 1줄, 병종별 1행) |
| **L0b** | `SYSTEM` 문장 압축(중복 문장 제거, 예시 1개 유지, 스키마 힌트는 그대로) | 787 → **≈690**(−97) | 규칙·스키마 항목은 전부 유지, 서술만 조인다 |
| **L1a** | `air.own_airspace` 셀 나열 → **직사각형 런**(`{x0,y0,x1,y1,ctrl}`) | 1,359 → ≈90자 (≈**−317**) | 정보 손실 0 (50셀 = 사각형 1개) |
| **L1b** | 기본값 필드 생략(`waypoint:null`, `posture:"IDLE"`, `suppression:0`) | ≈**−95** | 스키마 기본값과 동일(수신 측이 복원) |
| **L1c** | `sector`를 `{x,y}` → `[x,y]` | ≈**−40** | 스키마 문서화 1줄 |
| **L2** | `contacts` 24 → 12 → 8, `events` 12 → 8 → 4 (오래된 것부터) | 최대 ≈**−75** | 최근 접촉·사건 우선. 잘린 수를 `prompt_budget.trims`에 기록 |
| **L3** | 플레이북 절 삭제(AIR → SUPPLY → INTENT → FIRES 순, 절당 하한 40토큰) | 최대 −180 | 절 단위라 문장이 깨지지 않는다. `playbook_trimmed=true` |
| **L4** | 그래도 초과 → **호출하지 않는다** | — | `SKIPPED` + `reason=prompt_over_cap`, `order_validity` 분모 제외 |

L0~L1은 **코드 변경 1회**(항상 켜짐)이고, L2~L3은 **런타임 절삭**이며, L4는 **정직한 포기**다. L0~L1 합계 ≈ **−727 토큰** → 2,505 → **≈1,778**, 여기에 플레이북 250 + 기억 120을 더해 **≈2,148** — 2,200 아래로 들어간다. L2(접촉 12·사건 8)는 여유분으로 남기고, 더 조이지 않는다. P4-0에서 상한 테스트가 이 합을 강제한다.

> **주의**: 상한은 "압축해서 무엇이든 넣는다"가 아니다. **섹션별 상한이 먼저**이고, 총합 상한은 두 번째 방어선이다. 온톨로지 요약이 165를 넘으면 카탈로그를 자르는 게 아니라 **요약 생성기를 고친다**.

### 7.4 계측

```jsonc
// routing.jsonl 한 행에 실린다
"prompt_budget": {
  "estimated_tokens": 2180,
  "sections": {"system": 690, "scenario": 55, "ontology": 165, "playbook": 250,
               "memory": 120, "snapshot": 900},
  "trims": ["L2.contacts=12", "L2.events=8"],
  "over_cap": false,
  "actual_prompt_tokens": 2357        // 응답 usage에서 사후 기록
}
```

- `actual > estimated × 1.15`가 3회 연속이면 `metrics.json`에 `prompt_budget.drift_alarm=true`와 경고 1줄. 자동으로 상한을 올리지 않는다.
- `actual > 2,200`인 호출은 `over_cap_actual=true`로 남기고 리포트에 센다(모의 성공 금지: 상한을 넘긴 채 "지켰다"고 쓰지 않는다).
- 지표: `prompt_tokens.p50/p95`, `prompt_budget.trim_rate`, `prompt_budget.over_cap_rate`, `cost_per_decision_usd_micro`.

### 7.5 캐시와의 상호작용

- prefix(규칙+온톨로지+플레이북+기억)는 `(static_context_id, agent_prefix_id, seat_id)`로 캐시한다. 세대가 바뀌면 `agent_prefix_id`가 바뀌어 **새 캐시 줄**이 된다(I-3).
- 절삭이 prefix를 건드리면 캐시가 깨진다 → **prefix 절삭 금지**(L3은 로드 시에만, `playbook_trimmed`로 세대에 동결). L2(동적)만 런타임 절삭이다.
- 캐시 히트율이 90% 미만이면 원인은 대개 "동적 값을 prefix에 넣었다"이다 → `prompt.py`가 prefix에 틱·접촉·의도를 넣지 않는다(기존 규칙 유지).

### 7.6 비용 회계

| 단가 | v0.1(2,676 in) | v0.2(2,200 in) | 차이 |
|---|---|---|---|
| 입력(140 µUSD/1k) | 375 | **308** | −18% |
| 출력(200 토큰, 280 µUSD/1k) | 42(150 out) | 56 | (명령 상한 10으로 출력↑) |
| 호출당 | 417 | **364** | −13% |
| 45분/진영(540 호출) | — | **$0.197** | v0.1 1,620 호출 $0.676 대비 **−71%** |

---

## 8. 모멘트 라우팅 (v0.1 유지 + 좌석·데드라인 갱신)

### 8.1 입력 — `RouterContext`

전부 정수·불리언이다. 문자열은 열거형 라벨뿐이고 자유 텍스트는 없다(I-4).

| 필드 | 뜻 | 출처 |
|---|---|---|
| `seat_id`, `role`, `formation_id` | 좌석 식별 | `harness/seat.py` |
| `tick`, `elapsed_ms` | 관측 시각, 제출 뒤 흐른 시간 | 하네스 |
| `deadline_ms` | **실효** 데드라인 = 좌석 데드라인(§4.3, v0.2에서는 명목과 같다) | 좌석 |
| `urgency`, `urgency_terms` | 긴급도 점수와 기여 항(§8.4) | 스냅샷 + 세션 상태 |
| `consecutive_timeouts` | 이 좌석의 연속 TIMEOUT 수 | 하네스 |
| `last_orders_count` | 직전 관측의 유효 명령 수 | 하네스 |
| `budget_micro_left` | 진영 잔여 예산(µUSD, `None` = 무제한) | `BudgetLedger` |
| `prior_p95_ms[tier]` | 티어별 지연 사전(경기 시작 동결) | `stats.json` |
| `tier_history` | 최근 5회 선택(에스컬레이션 진동 방지) | 세션 |

### 8.2 출력 — `TierPlan`

| 필드 | 뜻 |
|---|---|
| `tier` | `fast` \| `deep` \| `none`(호출 안 함) |
| `timeout_ms` | 이 호출의 타임아웃(≤ 실효 데드라인) |
| `max_output_tokens` | 티어 상한(명령 수 × 여유) |
| `fallback_tier` | 실패 시 재시도 티어(없으면 `None`) |
| `reason` | `fast_prior_fits`, `deep_urgency`, `budget_guard`, `no_tier_fits`, `escalate_after_timeout`, `prompt_over_cap` |
| `deadline_margin_ms` | `deadline_ms − prior_p95_ms[tier] − safety_ms` |

### 8.3 결정 규칙 (순수)

```text
plan(ctx):
  # 1. 후보 = 그 좌석이 허용한 티어 (bundle.seats[seat_def].tiers)
  # 2. 각 후보의 여유
  margin[t] = ctx.deadline_ms - ctx.prior_p95_ms[t] - safety_ms
  feasible  = { t | margin[t] >= min_margin_ms }
  # 3. 예산 가드 (무제한이면 통과). v0.2: µUSD 비교
  if ctx.budget_micro_left is not None and ctx.budget_micro_left < cost_estimate_micro(deep):
      feasible -= {deep}
  # 4. 선택
  if not feasible:                        return none, "no_tier_fits"
  if ctx.urgency >= deep_min_urgency and deep in feasible:
                                            return deep, "deep_urgency"
  if ctx.consecutive_timeouts >= escalate_after_timeouts and deep in feasible:
                                            return deep, "escalate_after_timeout"
  return fast(또는 남은 것 중 최저비용), "fast_prior_fits"
```

긴급도 점수(가중치 합, 정수):

| 신호 | 뜻 | 기본 가중치 |
|---|---|---|
| `comms_severed` | 내 제대 중 `SEVERED` 존재 | 3 |
| `msr_degraded` | 보급로 `DEGRADED`/`SEVERED` | 3 |
| `objective_lost` | 목표 상태 `ENEMY` 전환(최근 300틱) | 3 |
| `contact_within_3` | 3 sector 내 접촉 | 2 |
| `no_orders_last_2` | 최근 두 관측 모두 유효 명령 0 | 1 |
| `intent_age_over_450` | 의도 경과 45초 초과 | 1 |

임계값(`deep_min_urgency`, `min_margin_ms`, `safety_ms`, 가중치)이 **학습 대상**이다(§10.4 M-4). 초기값은 `g000`으로 동결한다.

### 8.4 지연 사전

- 모델 지연은 참가자가 측정할 수 있는 **유일한 자기 성질**이다. `routing.jsonl`에서 티어별 p95를 만들어 "이 티어는 이 데드라인에 못 들어온다"를 숫자로 안다.
- 사전은 **경기 시작에 동결**(경기 중 갱신은 I-3 위반). 첫 경기는 보수적 기본값(`fast` 60% 데드라인, `deep` 95%)에서 시작하고 `stats.json`에 `source: "prior"|"measured"|"imported"`를 남긴다.
- 사전이 틀리면 `TIMEOUT`이 늘고 다음 세대의 R-2(`prior_recalibrate`)가 고친다.

### 8.5 실패·에스컬레이션

| 상황 | 처리 | 계상 |
|---|---|---|
| `no_tier_fits` | **호출하지 않는다.** 빈 명령 반환. 부대는 마지막 태스크 지속 | `decisions.SKIPPED` + `reason=no_tier_fits`, 비용 0 |
| `prompt_over_cap` | 호출하지 않는다(L4) | `SKIPPED` + `reason=prompt_over_cap` |
| 타임아웃 | 재시도 없음(데드라인 이미 지남). 다음 관측에서 연속 타임아웃 규칙이 `deep`을 **검토**한다 | `TIMEOUT`, 티어별 카운트 |
| 스키마 위반 | 기존 규칙 그대로 1회 재요청(같은 티어). 그래도 실패면 폐기 | `orders_dropped`, `retries` |
| 어댑터 오류(5xx·연결) | 1회 재시도 후 폐기. 연속 3회면 그 티어를 이번 경기에서 제외 | `ERROR`, `tier_disabled` |
| 예산 소진 | 해당 진영 `SKIPPED`(기존 동작), 라우터는 호출되지 않는다 | `exhausted_reasons` |

> **함정 하나**: 어댑터가 `no_tier_fits`로 빈 배열을 돌려주면 현재 스케줄러는 `OK`로 기록한다(명령 0건 정상 결정과 구분 불가). P4-4에서 하네스가 `RouteRecord.reason`을 읽어 **`SKIPPED`로 강등 기록**한다. 이 한 줄이 없으면 "타임아웃 0%"가 라우터의 회피로 만들어진 가짜 성적이 된다.

### 8.6 `routing.jsonl` (v0.2 필드)

```json
{"tick":1200,"side":"BLUE","seat_id":"BLUE:BLU-FMN-01","role":"COMMANDER",
 "formation_id":"BLU-FMN-01","decision_seq":24,
 "bundle_id":"blue-anvil","generation":3,"bundle_hash":"6f1c…","playbook_sha":"9a3e…",
 "chosen_tier":"fast","fallback_tier":"deep","policy":"deadline_first",
 "deadline_ms":2000,"elapsed_ms":0,
 "urgency":4,"urgency_terms":["contact_within_3","no_orders_last_2"],
 "prior_p95_ms":620,"safety_ms":250,"deadline_margin_ms":1130,
 "prompt_budget":{"estimated_tokens":2180,"sections":{...},"trims":[],"over_cap":false},
 "outcome":"OK","adapter_latency_ms":548,"orders":6,"dropped":0,"retries":0,
 "escalated":false,"reason":"fast_prior_fits","cost_usd_micro":364,"order_ids":["ord-001200-000"]}
```

조인 키: `(side, seat_id, tick, decision_seq)` + `order_ids`(§부록 E).

### 8.7 지표

| 지표 | 정의 | 왜 |
|---|---|---|
| `model_tier_used` | 티어별 결정 수 | 라우팅이 실제로 움직였나 |
| `tier_entropy` | 티어 분포의 정규화 엔트로피 | 항상 deep으로 수렴했는지 |
| `deadline_margin_ms` p50/p95 | §8.2 값의 분포 | 아슬아슬하게 굴리는지 |
| `escalate_rate` | `escalated=true` 비율 | 긴급도 판단의 빈도 |
| `no_tier_fits_rate`, `prompt_over_cap_rate` | 호출 포기 비율(사유별) | 사전·상한이 보수적인지 |
| `timeout_by_tier` | 티어별 TIMEOUT 수 | 사전 정확도 |
| `cost_per_decision_usd_micro` | `cost_usd_micro / calls` | 비용 축(µUSD) |
| `cost_per_point` | 비용 ÷ 획득 점수 | 승률×비용 결합 |
| `valid_orders_per_1k_tokens` | 유효 명령 ÷ 입력 토큰/1000 | 토큰 효율 |
| `prompt_tokens.p50/p95` | 실제 입력 토큰 | 상한 준수 |
| `credit.mean_milli`, `credit.by_tier` | §9.8 | 결정 품질 |

---

## 9. 결정 단위 신용 할당 (F-5)

### 9.1 왜 승패 1비트로는 안 되는가

- 45분 매치에서 한 진영의 결정은 약 **360건**(평균 길이 6,000틱, P-기본 120건)이다. 승패는 그 전체에 대해 **1비트**다. 결정당 정보량은 1/360 비트 — 옳은 결정과 틀린 결정이 같은 신호를 받는다.
- 그래서 "졌으니 플레이북을 고친다"는 **무작위 대입**이 된다. 팔레트(R-1) 상한 +20% 안에서 무엇을 고칠지가 승패로 정해지지 않는다.
- 반대로 결정 직후 구간은 **수치가 움직인다**: 교전 교환비, 목표 점유, 보급/통신 회복, 유효 명령률, 데드라인 여유. 이 국지 델타를 결정에 붙이면 학습 신호가 수십 비트가 된다.

### 9.2 무엇을 재는가 — `DecisionTrace`

결정 1건당 한 행. **모든 값이 정수**다.

| 그룹 | 필드 | 출처 |
|---|---|---|
| 식별 | `match_id`, `side`, `seat_id`, `formation_id`, `decision_seq`, `tick`, `tier`, `status` | 스케줄러 |
| 명령 | `issued`, `accepted`, `rejected_by_reason`, `order_ids` | OrderRouter |
| 창 | `window_short=(t, t+150)`, `window_long=(t, t+300)`, `truncated` | 하네스 |
| 교환 | `own_strength_open`, `own_strength_lost`, `enemy_units_destroyed_in_contact` | 자기 진영 시야 + 확인 격추 |
| 목표 | `objective_holder_changes` (목표별 +1/0/−1, 가중) | 공개 정보(점유 상태) |
| 보급 | `msr_integrity_open/close` (0..1000) | 자기 보급로 |
| 통신 | `linked_units_open/close` | 자기 부대 |
| 유효성 | `validity_permille` (accepted/issued) | 판정 결과 |
| 여유 | `deadline_margin_ms`, `late`(0/1) | `routing.jsonl` |
| 결과 | `credit_milli_short`, `credit_milli_long`, `credit_milli` | §9.4 |

### 9.3 창·중복 귀속·절단

```text
W_short = 150틱 (3 cadence)   W_long = 300틱 (2×W_short)
열기: 결정이 하네스에 회수된 틱 t (관측 틱이 아니라 판정 틱 — 지연이 신용에 섞이지 않게)
닫기: t + W. 매치가 끝나면 잘린다.
```

- **중복 귀속**: 같은 진영에서 창이 겹치는 결정이 여럿이면 델타를 **균등 분할**한다: `share = 1 / max(1, 겹치는 결정 수)`. 겹침은 결정 순서·틱만으로 결정론적으로 계산된다. 이 규칙은 "누가 했는지"를 정확히 모른다는 사실을 **숨기지 않고** 신호를 희석한다 — 신용은 순위·근거용이라는 §9.4의 전제와 일치한다.
- **명령 없는 결정**: `issued=0`이면 교환·목표 항은 자기 몫을 받지 않고(분할에서도 빠진다), `validity_milli`는 0(비율 정의 없음), `late` 항만 남는다. **아무것도 안 한 결정이 남의 성과를 받지 않는다.**
- **절단**: 매치 종료로 창이 잘리면 `truncated=true`, 집계(`credit.mean`)에서 제외하고 원자료에는 남긴다.
- **동결된 첫 300틱**: 시드 효과를 빼기 위해 `tick < 300` 결정은 학습 집계에서 제외(원자료는 유지). 이건 보정이 아니라 **워밍업 배제**이며, 규칙에 적어 둔다.

### 9.4 산식 (정수, milli)

```text
own_loss_milli     = own_strength_lost * 1000 // max(1, own_strength_open)
kill_milli         = min(1000, 250 * enemy_units_destroyed_in_contact)
exchange_milli     = clamp(kill_milli - own_loss_milli, -1000, 1000)

objective_milli    = clamp(sum(w * change) * 250, -1000, 1000)          # w ∈ {1..5}, change ∈ {-1,0,1}
msr_milli          = clamp(msr_integrity_close - msr_integrity_open, -1000, 1000)
comms_milli        = clamp(linked_close - linked_open, -20, 20)          # 유닛 수 차이
validity_milli     = clamp(validity_permille - 900, -1000, 1000)         # 90%를 기준선으로
late_milli         = -1000 if late else 0

credit_milli = ( 400*exchange_milli + 300*objective_milli + 100*msr_milli
               + 80*comms_milli + 60*validity_milli + 60*late_milli ) // 1000

credit_milli_total = ( 3*credit_short + 2*credit_long ) // 5
```

- 가중치 합 = 1,000. **가중치는 동결 대상**이다(심판을 학습하지 않는다, §10.8). P4-6에서 민감도 분석(가중치 ±20%)만 한다.
- `credit_milli ∈ [-1000, 1000]`. 0은 "중립", 음수는 "국지적으로 손해".
- **가치함수가 아니다.** Σcredit ≠ 승패, 할인 보상도 아니다. RL 보상으로 쓰지 않는다(쓰려면 별도 설계·승인). 쓰임은 네 가지: ① 리플렉터 근거의 **순위** ② 실패 분류의 **가중** ③ 세대 간 결정 품질 **비교** ④ 게이트의 **보조 지표**.

### 9.5 정보 격리 (I-6 강화)

| 입력 | 허용 | 이유 |
|---|---|---|
| 자기 명령·판정 | O | 자기 것 |
| 자기 유닛 손실·보급로·통신 | O | 스냅샷에 이미 있다 |
| **상대 손실의 크기** | **X** | 정보 비대칭. 대신 **확인 격추 수**(`enemy_units_destroyed_in_contact`)만 |
| 상대 명령·근거·프롬프트 | X | 상대 아티팩트 |
| 전체 `events.jsonl` | **X(리플렉터)** | 적 측 사건이 섞인다 |

그래서 v0.2는 리플렉터 입력을 **진영별 투영 파일**로 준다:

```text
runs/{id}/credit.BLUE.jsonl     # BLUE 결정만, 적 손실 크기 없음
runs/{id}/orders.BLUE.jsonl     # BLUE 명령만 (상대 rationale 제거)
runs/{id}/events.BLUE.jsonl     # side==BLUE 또는 side==null 인 사건만
```

전체 `orders.jsonl`·`events.jsonl`은 **사람 도구·웹·감사용**으로 남기고, **리플렉터 경로에서는 읽지 않는다**(경로 화이트리스트 테스트). v0.1은 `events.jsonl`을 리플렉터 입력으로 적어 두었는데, 그것은 적 손실·적 국면 전환을 학습에 흘리는 구멍이었다 — v0.2에서 막는다.

### 9.6 산출물·재현

- 저장: `runs/{id}/credit.{SIDE}.jsonl` (압축 없음, P-기본 540행 × ~250 B ≈ **135 KB/진영**(45분), 평균 120행 ≈ 30 KB, gitignore).
- **재계산**: `cg league credit --match <id>`가 `orders.jsonl` + `locks.jsonl` + 시나리오로 매치를 재생하며 신용을 다시 계산하고, 저장된 파일과 **비트 단위 비교**한다. 하네스·러너가 결정론적이므로 가능하고, 이 테스트가 "신용은 아티팩트에서 유도된다"를 증명한다(`[T0]`).
- 행 수 검사: `len(credit.{SIDE}.jsonl) == decisions.{SIDE}` (`SKIPPED` 포함 — 호출하지 않은 결정도 행을 남긴다).

### 9.7 리플렉터·게이트 입력

| 쓰임 | 규칙 |
|---|---|
| 실패 분류 가중 | `failure_class`별 **신용 평균**. `mean_credit < 0`이고 표본 N≥5일 때만 그 분류를 "학습 대상"으로 올린다 |
| 제안 근거 | `evidence.decisions`에 **신용 하위 5건**의 `decision_seq`·`tick`·`credit_milli`를 넣는다. 근거 없는 텍스트 패치는 여전히 금지(I-8) |
| 후보 순위 | 같은 시드 집합에서 `mean_credit`이 앞선 후보를 먼저 게이트에 올린다(게이트 rung 비용 절감) |
| 게이트 | `mean_credit` 하락 > 10%면 `gate.json`에 `credit_regression: true` + **사람 검토 플래그**(자동 탈락은 아니다 — 앵커 승률이 우선) |
| 표·리포트 | `vs_anchor`, `cost_per_point` 옆에 `credit_mean`을 병기. **단독 인용 금지** |

### 9.8 지표·주장

```jsonc
"credit": {
  "mean_milli": 42, "p10": -180, "p50": 35, "p90": 210,
  "by_tier": {"fast": 38, "deep": 71},
  "by_status": {"OK": 55, "SKIPPED": -20, "TIMEOUT": -140},
  "by_failure_class": {"reject_out_of_range": -96, "idle_no_orders": -48},
  "samples": 118, "excluded_truncated": 6, "excluded_warmup": 4
}
```

C-9의 검증: ① 신용 하위 20% 결정의 거부 사유 분포가 상위 20%와 다른가(카이제곱, n 명기) ② 신용을 근거로 낸 제안 vs 승패만 근거로 낸 제안의 앵커 승률 차이(짝 시드, 2회 진화). 둘 다 `[T2]`이고, 실측 없이는 "신용이 학습을 낫게 한다"고 쓰지 않는다.

---

## 10. 전후 자가성장

### 10.1 루프

```text
  [매치·시즌 아티팩트 — 자기 진영 투영만]      (I-6)
        │
        ▼
  diagnose ── 결정론 분류기(LLM 판정 금지) + credit 교차표   failure_class + 근거 행
        │
        ▼
  propose ── 변이 연산 M-*/R-* (상한·근거 필수)              proposals.jsonl
        │
        ▼
  build ──── 후보 번들 파일 생성(새 디렉터리)                g{N+1}-cand-{k}
        │
        ▼
  gate ───── 짝 비교: 고정 앵커 2종 + held-out 시드 + rung    gate.json
        │
        ▼
  promote ── pointer.json 교체 + releases.md (사람 승인)      SD-6
        │
        ▼
  [다음 시즌]
```

### 10.2 리플렉터가 읽는 것 (진영별 투영)

| 파일 | 쓰는 필드 | 진단에 쓰는 법 |
|---|---|---|
| `runs/{id}/orders.{SIDE}.jsonl` | `tick`, `status`, `reason`, `detail`, `order.kind`, `order.unit_id`, `order.target` | 거부 사유·중복 사격·엉뚱한 표적 |
| `runs/{id}/events.{SIDE}.jsonl` | `tick`, `kind`, `sector`, `summary` | 통신 두절 구간·소티 손실·국면 전환 |
| `runs/{id}/credit.{SIDE}.jsonl` | §9.2 전 필드 | 결정 단위 근거·순위 |
| `metrics.json` | `orders.*`, `decisions.*`, `llm.*`, `routing.*`, `credit.*` | 실패율·비용·캐시 |
| `routing.jsonl` (자기 진영 행만) | `chosen_tier`, `deadline_margin_ms`, `outcome`, `reason`, `prompt_budget` | 라우팅 실패·사전 오차·상한 절삭 |
| `manifest.json` → `bundle` | `bundle_id`, `generation`, `bundle_hash`, `ontology_hash` | 세대·카탈로그 대조 |

**읽지 않는 것**: 상대 번들 파일, 상대 명령의 `rationale`, 상대 신용 행, 전체 `orders.jsonl`·`events.jsonl`.

### 10.3 진단 — 결정론 분류 (+ 신용 가중)

| `failure_class` | 판정 규칙(요약) | 신용 신호 | 겨냥 연산 |
|---|---|---|---|
| `timeout_deadline` | `decisions.TIMEOUT` ≥ 15% & `deadline_margin_ms < 0` 행 존재 | `by_status.TIMEOUT` 음수 | R-2, M-2 |
| `timeout_adapter` | `ERROR`/`TIMEOUT`이 특정 티어에 ≥70% | — | R-2, M-1 |
| `schema_drop` | `dropped_by_adapter/(accepted+dropped) ≥ 0.10` | 음수 | R-3, M-3 |
| `reject_out_of_range` | `by_reason.OUT_OF_RANGE` 상위 | 그 결정 신용 평균 | R-1, M-5 |
| `reject_wrong_platform` | `by_reason.WRONG_PLATFORM` 상위 | 음수 | R-1 |
| `reject_comm_severed` | `by_reason.COMMS_SEVERED` 상위 | 음수 | R-1 |
| `human_lock_clash` | `by_reason.HUMAN_LOCK` 상위 | 음수 | R-1 |
| `duplicate_fire` | `by_reason.DUPLICATE` 상위 | 음수 | R-1 |
| `idle_no_orders` | `issued==0` 비율 ≥ 20%(성공 관측 기준) | `SKIPPED` 음수 | R-1, M-6 |
| `intent_drift` | `intent_ref` 미기재 ≥ 20%(두절 제외) | 음수 | R-1, M-6 |
| `msr_neglect` | MSR `SEVERED` ≥ 600틱 & 공병 명령 0 | 음수 | R-1, M-7 |
| `air_waste` | `SORTIE_LOST` ≥ 3 & SEAD 선행 0 | 음수 | R-1, M-8 |
| `tier_mismatch` | `fast` 관측 중 `adapter_latency_ms > prior_p95×1.5` ≥ 10% | — | R-2 |
| **`credit_negative_cluster`** (v0.2) | 같은 좌석·같은 절(플레이북 절) 결정의 신용 평균이 전체 평균 − 2σ 미만, N≥8 | 정의상 음수 | R-1(해당 절) |

마지막 분류가 F-5의 직접 산물이다: **승패가 아니라 "이 결정 묶음이 국지적으로 손해였다"** 를 근거로 절을 지목한다.

### 10.4 변이 연산

M = 구조·파라미터, R = 반성 변이(근거 필수). 모든 연산은 상한을 스스로 강제하고 초과 시 `None`을 돌려준다.

| ID | 연산 | 전제 | 변환 | 상한 |
|---|---|---|---|---|
| M-1 | `tier_add` | 티어 하나뿐 | 슬롯 티어 목록에 `deep` 추가 | 티어 ≤ 2 |
| M-2 | `timeout_tune` | 티어 timeout < 좌석 데드라인 | `timeout_ms` ±20%(100 ms 단위) | 좌석 데드라인 이하 |
| M-3 | `output_trim` | `dropped_by_adapter`에 잘림 의심 | `max_output_tokens` −100, 하한 200 | ≥ 200 |
| M-4 | `threshold_shift` | `deep_urgency`/`min_margin_ms` 존재 | ±1 또는 ±100 ms | 값당 세대 1회 |
| M-5 | `range_check_first` | `reject_out_of_range` 상위(신용 음수) | 플레이북 `FIRES` 절에 사거리 확인 문장 1개 | 절당 2개 |
| M-6 | `intent_anchor` | `intent_drift`/`idle_no_orders` | `INTENT` 절에 `intent_ref` 유지 문장 | 절당 2개 |
| M-7 | `msr_priority` | `msr_neglect` | `SUPPLY` 절에 공병 우선 문장 | 절당 2개 |
| M-8 | `sead_first` | `air_waste` | `AIR` 절에 SEAD 선행 문장 | 절당 2개 |
| M-9 | `cadence_shift` (v0.2) | 좌석 반응 지연이 신용 하락과 상관 | cadence 30↔50↔75 (±1단계) | 프리셋 경계 |
| **M-10** | `max_orders_tune` (v0.2) | `idle_no_orders`·`over max_orders` 폐기 동시 발생 | ±2 (6..12) | 6..12 |
| R-1 | `playbook_patch` | 특정 `failure_class` 근거 N≥5 & 신용 음수 | 해당 절 끝에 교정 문장 1개 | 전체 +20%, 세대당 3패치, **섹션 상한 250토큰** |
| R-2 | `prior_recalibrate` | `tier_mismatch`/`timeout_by_tier` | p95를 실측으로 대체(세대 시작 1회) | 값 1개 |
| R-3 | `schema_repair` | `schema_drop` 반복 | 재시도 메시지 문구를 짧게(1회) | 1회 |
| R-4 | `memory_prune` | 메모리 > 상한(120토큰) 또는 무효 교훈 | 근거 없는 줄 삭제, 최신 유지 | 삭제만 |
| **R-5** | `prompt_section_rebalance` (v0.2) | 상한 내에서 절삭이 잦은 섹션 | 플레이북 vs 기억 토큰 배분 ±10% | 총합 2,200 불변 |

> 모든 텍스트 연산은 **섹션 상한**(§7.1) 안에서만 움직인다. 학습이 프롬프트 예산을 밀어 올려 상한을 깨는 경로를 만들지 않는다.

### 10.5 제안 형식

```json
{
  "proposal_id": "p-0007",
  "bundle_id": "blue-anvil",
  "from_generation": 3,
  "operator": "R-1.playbook_patch",
  "failure_class": "reject_out_of_range",
  "evidence": {
    "rows": 14, "of_orders": 312,
    "decisions": [
      {"decision_seq": 118, "tick": 812, "credit_milli": -410, "reason": "OUT_OF_RANGE"},
      {"decision_seq": 121, "tick": 902, "credit_milli": -260, "reason": "OUT_OF_RANGE"}
    ],
    "mean_credit_milli": -196,
    "sample": [{"match_id": "m-…", "tick": 812, "order_id": "ord-000812-001",
                "reason": "OUT_OF_RANGE", "detail": "support_fire 9>8"}],
    "seeds": [7, 8, 9]
  },
  "patch": {"target": "playbook.md", "section": "FIRES", "op": "append",
            "text": "Check capability range from the ONTOLOGY block before every support_fire; 8 sectors is the howitzer limit."},
  "caps_check": {"patches_in_section": 1, "length_delta_ratio": 0.06,
                 "tokens_added": 48, "section_tokens_after": 214},
  "expected": {"reject_out_of_range_per_100_orders": "down", "cost_delta_ratio": 0.0},
  "status": "proposed"
}
```

### 10.6 게이트 — **확정: 고정 앵커 승격** (F-6)

후보 세대 `g{N+1}-cand-k`는 다음을 **전부** 만족해야 승격 후보가 된다.

| # | 조건 | 계산 |
|---|---|---|
| G-1 | **구조 무결** | `bundle.toml` 검증, `bundle_hash`, 섹션 상한(§7.1), N-12(적 텍스트 없음) |
| G-2 | **앵커 대비 비열등** | 고정 앵커 2종(룰봇 강앵커, 직전 챔피언)에 대해 paired 승률 **하락 ≤ 3%p** |
| G-3 | **명령 유효율 바닥** | `order_validity ≥ 0.95`(P2-1 계약) |
| G-4 | **비용 상한** | `cost_usd_micro_per_match` 증가 ≤ 20% (아니면 Pareto 우위일 때만) |
| G-5 | **held-out 시드** | 진화 시드(7~26)와 다른 시드(27~46)에서도 G-2·G-3 |
| G-6 | **표본** | rung 1: n=5 → rung 2: n=15 → 최종 n=20, 모두 **짝 시드** |
| G-7 | **노이즈 규칙** | rung 단일 5%p 미만 차이는 순위로 쓰지 않는다. 최종 Wilson 95% CI, 겹치면 더 싼 쪽 |
| **G-8** | **상한 준수** (v0.2) | `prompt_budget.over_cap_actual == 0` (상한을 넘긴 호출이 한 건도 없어야) |
| **G-9** | **카탈로그 동일** (v0.2) | 후보·앵커 매치의 `ontology_hash`가 전부 같다(카탈로그 학습 금지의 실행 검사) |

`— ASHA식 예산`: 후보 k개를 한꺼번에 20시드로 돌리지 않는다. `n=5 → 15 → 20`, 후보 수 `2×슬롯 → 슬롯`. 예산으로 잘렸으면 `truncated: true` + **승격하지 않는다**.

`— 행동 지문(선택)`: 같은 플레이북 텍스트가 다른 순서로 붙은 후보는 실행 거동이 같을 수 있다. 첫 rung 앞 5시드 결과 지문 `(seed, win)`으로 묶어 대표 1개만 남긴다.

`— 신용 보조`: `gate.json`에 `credit_mean_before/after`를 쓰고 하락 > 10%면 `credit_regression: true`(사람 검토 플래그). **자동 탈락 사유가 아니다** — 판정은 앵커 승률이 한다.

### 10.7 아카이브·승격·롤백

- 아카이브 디스크립터: `(cost_usd_micro_bin, win_rate_bin)` — 6×6 정수 로그 빈. 교체는 사전순 `(게이트 통과, 승률, −비용, bundle_hash)`로 결정적.
- 승격: `pointer.json` 교체 + `releases.md` 한 줄 + `manifest.json`의 세대 번호. 파일은 지우지 않는다.
- 롤백: `cg league rollback --bundle blue-anvil --to g003` → 포인터만 되돌린다. **롤백은 매치를 되돌리지 않는다**(이미 치른 비용·결과는 남는다).

### 10.8 학습 금지 목록 (하드 경계)

| 대상 | 이유 |
|---|---|
| `core/` 어떤 파일 | SD-1, N-4·N-5, 결정론 |
| `scenarios/` | 시나리오는 통제 변수 |
| `data/ontology.json` | `ontology_hash`가 `state_hash`에 들어간다(N-17, H-1) |
| `BalanceProfile`·`BAND_EFFECTS` | 밸런스 계수는 별도 PR·사람 판단 |
| 평가 시드·앵커 번들 | 자기 시험 문제를 고치지 못하게 |
| 게이트 임계값·채점 함수 | 심판을 학습 대상에서 제외 |
| **신용 가중치·창 길이** (v0.2) | 심판의 일부다. 바꾸려면 새 설계·새 시즌 |
| 단가 카드(`PriceCard`) | 비용 축을 스스로 싸게 만들지 못하게 |
| **프롬프트 섹션 상한**(§7.1) | 상한을 올려 "예산 준수"를 만들지 못하게 |
| 상대 번들·상대 투영 파일 | I-6 |
| 로그·아티팩트 | 사후 조작 금지. 리플렉터는 읽기만 |

### 10.9 "모의 성공 금지" 매핑

| 상황 | 잘못된 처리 | 이 설계의 처리 |
|---|---|---|
| fixture 모드에서 세대가 이김 | "개선됐다" | `[T0]` 배관 증거. 표에 `provider_mode=fixture` |
| `no_tier_fits`·`prompt_over_cap`으로 호출 안 함 | "타임아웃 0 = 안정" | `SKIPPED`로 따로 세고 분모 제외 |
| 예산으로 후보 잘림 | "후보 1개 통과" | `truncated: true` → 승격 금지 |
| 자기 대전 승률 상승 | "강해졌다" | 앵커 대비 절대 승률만 증거(C-8) |
| **신용 평균 상승** (v0.2) | "좋아졌다" | 신용은 순위·보조. 승격은 앵커 승률만(C-9) |
| **상한 초과 호출** (v0.2) | "예산 지켰다" | `over_cap_actual`로 세고 G-8에서 탈락 |
| 시드 일부만 성공 | "평균 상승" | n은 실제 실행 수로 기록 |
| 앵커를 새로 만듦 | "이겼다" | 앵커는 시즌 내 동결, 교체는 시즌 경계에서만 |

### 10.10 예산 가드 (µUSD)

| 가드 | 기본값 | 동작 |
|---|---|---|
| `CG_ALLOW_REAL` + `CG_MAX_USD` | 없음 | `real` 모드 리그·게이트는 **둘 다 있을 때만** 시작(AGENTS §6.5) |
| `season.max_usd` | 설정 | 다음 매치 비용을 µUSD로 투영해 초과 시 시작하지 않는다. `n`은 실제로 돈 매치 수 |
| `rung.max_usd` | 설정 | rung 중단, `gate.json`에 `truncated: true` |
| `per_side.max_cost_usd_micro` | 무제한 | `AgentQuota.max_cost_usd_milli`를 **micro로 대체**(milli는 deprecated) |
| `budget_guard_action` | `stop` | `stop` \| `downgrade`(그 관측만 `fast`) |

---

## 11. 리그 운영

### 11.1 시즌

```toml
# league/seasons/s-2026-12-a/season.toml
[season]
id = "s-2026-12-a"
scenario = "sc-east-coast-01"
seeds = "7-26"            # 진화용
holdout = "27-46"         # 게이트 전용
swap = true
ticks = 27000
max_usd = 6.00
prompt_cap_tokens = 2200  # v0.2: 시즌 차원에서도 고정

[[entrant]]
bundle = "blue-anvil"
side = "BLUE"             # 좌석은 번들이 소유한다(단일 출처)

[[anchor]]
bundle = "anchor-rulebot-strong"
side = "RED"

[[anchor]]
bundle = "champion-s-2026-11"
side = "RED"
```

### 11.2 앵커와 자기 대전 (확정)

- 앵커는 시즌 내 **바이트 동결**(`bundle_hash` 고정, 진화 금지).
- 앵커도 같은 스키마의 번들이다 — 룰봇 앵커는 `adapter="rulebot"`(0토큰), 챔피언 앵커는 지난 시즌 마지막 세대 디렉터리 복사본. 앵커전도 같은 코드 경로로 돈다.
- 표에 두 축을 따로 쓴다: `vs_anchor`(절대 강도), `vs_field`(상대 강도).
- 세대 승격은 `vs_anchor`로만 판정(G-2).
- **왜**: 자기 대전만 돌리면 둘이 같이 약해져도 승률 50%다(레드퀸). SD-6은 이 규칙을 확정 사항으로 못박는다.

### 11.3 테이블

```text
pair_score(a,b) = (a가 BLUE로 이긴 시드 수 + a가 RED로 이긴 시드 수) / (2n)
win_rate        = (wins + 0.5·draws) / n           (Wilson 95% CI)
seat_bias       = (BLUE 승 − RED 승) / n            ← |bias| > 0.15면 그 대진은 인용 금지
row             = {side, formation_id, 참가자 종류(bundle|human|rulebot), generation,
                   win_rate, vs_anchor, cost_usd_micro_per_match, credit_mean, n}
```

### 11.4 매치 볼륨·비용 (v0.2)

| 좌석 | cadence | 결정/진영(45분) | 결정/진영(평균 6,000틱) |
|---|---|---|---|
| 부대 좌석 × 제대 수(현행 1) | 50 | 540 | 120 |
| (레거시 3좌석 대조군) | 150/30/50 | 1,620 | 360 |

```text
cost_match(µUSD) ≈ Σ_seat (calls_seat × (tokens_in × p_in_micro/1000 + tokens_out × p_out_micro/1000))
2,200 in + 200 out, $0.14/M·$0.28/M  →  308 + 56 = 364 µUSD/호출
45분: 540 × 364 = $0.197/진영   /   평균: 120 × 364 = $0.044/진영
```

### 11.5 CLI 초안 (설계만)

| 명령 | 용도 |
|---|---|
| `cg league run --season league/seasons/s-2026-12-a/season.toml` | 시즌 실행 → 테이블 |
| `cg league table --season s-2026-12-a` | `table.md` 재생성 |
| `cg league diagnose --season s-2026-12-a --bundle blue-anvil` | 분류·신용 교차표·제안(적용 안 함) |
| `cg league credit --match <id>` | 신용 재계산·저장본 대조(`[T0]`) |
| `cg league gate --bundle blue-anvil --candidate g004-cand-2` | 후보 게이트 |
| `cg league promote --bundle blue-anvil --candidate g004-cand-2` | 포인터 교체(사람 승인) |
| `cg league rollback --bundle blue-anvil --to g003` | 포인터 되돌리기 |
| `cg match run -c match.toml --blue-agent bundle:blue-anvil` | 단일 매치에 번들 사용 |
| `cg match verify --blue-agent … --contract 2` | 해시 계약 v2 검증 |

선택자는 `rulebot` / `llm[:MODEL]` / **`bundle:ID`** 세 가지. 기존 두 개는 동작 변경 없음.

---

## 12. 아티팩트·지표·리포트 확장

### 12.1 새 파일

| 경로 | 내용 | 커밋 |
|---|---|---|
| `runs/{id}/ontology.json` | 매치가 쓴 카탈로그 원문(≈10 KB) | X (gitignore) |
| `runs/{id}/routing.jsonl` | 결정별 라우팅+예산(§8.6) | X |
| `runs/{id}/credit.{SIDE}.jsonl` | 결정별 신용(§9.2) | X |
| `runs/{id}/orders.{SIDE}.jsonl`, `events.{SIDE}.jsonl` | 리플렉터용 진영 투영 | X |
| `manifest.json` → `bundle`, `hash_contract_version`, `ontology_hash`, `ontology_bake_hash` | 세대·지문·계약 | 매치마다 |
| `metrics.json` → `routing`, `credit`, `prompt_budget`, `llm.<SIDE>.by_tier` | §8.7·§9.8 | 매치마다 |
| `league/seasons/{id}/table.{json,md}` | 리그 표 | 승격 시 |
| `league/seasons/{id}/generations/{g}/{proposals.jsonl,gate.json,archive.json}` | 제안·게이트 | 승격 시 |
| `league/agents/{id}/releases.md` | 세대 이력 | O |

### 12.2 지표 추가 (`metrics.json` additive)

```jsonc
{
  "routing": {
    "by_tier": {"fast": 118, "deep": 2, "none": 0},
    "deadline_margin_ms": {"p50": 1130, "p95": 1420},
    "escalate_rate": 0.02, "no_tier_fits_rate": 0.0, "prompt_over_cap_rate": 0.0,
    "timeout_by_tier": {"fast": 3, "deep": 0},
    "cost_per_decision_usd_micro": 364
  },
  "prompt_budget": {"p50": 2180, "p95": 2196, "trim_rate": 0.12,
                    "over_cap_actual": 0, "drift_alarm": false},
  "credit": {"mean_milli": 42, "p10": -180, "p50": 35, "by_tier": {"fast": 38}},
  "llm": {"BLUE": {"by_tier": {"fast": {"calls": 118, "tokens_in": 259600,
                                        "cost_usd_micro": 36344, "latency_ms_avg": 540}}}}
}
```

기존 키는 이름·의미를 바꾸지 않는다. `cost_usd_milli`는 **표시용 파생값**(`micro // 1000`)으로 남기고, 판정·게이트·예산은 전부 `*_usd_micro`를 쓴다.

### 12.3 리포트

`report.md`의 다섯 절(요약·지표·장면·한계·재현)은 유지하고, 리그 리포트는 별도 문서로 둔다:

```markdown
# 리그 리포트 — s-2026-12-a
1. 요약: 참가 n, 매치 수, provider_mode, 총 비용(µUSD), hash_contract_version
2. 표: vs_anchor / vs_field / cost_per_match / order_validity / tier_mix / credit_mean (모두 CI·n)
3. 세대 이력: g000→g004, 채택/탈락 사유, 신용 회귀 플래그, 롤백 지점
4. 대표 장면: 라우팅·신용이 승부를 가른 장면 3개 (tick·티어·명령·credit·결과)
5. 한계: 비결정성, 표본, 앵커 동결의 의미, 신용은 인과가 아니다, 밸런스 계수 미변경
```

---

## 13. 구현 단계 (Phase 4 후보)

각 단계는 **그 자체로 검증 가능한 상태**로 끝난다. 앞 단계가 초록불이 아니면 다음으로 가지 않는다(AGENTS §1.2).

| # | 단계 | 내용 | 끝났다고 말할 수 있는 조건 | 등급 |
|---|---|---|---|---|
| **P4-0** | 계약 v2 | SPEC §4.2·§6.9·§7.4·§8.5·§10·§11.2, AGENTS N-21~N-26, `core/bake.py` 계약, `build_snapshot` 좌석 스펙 오버라이드, `hash_contract_version=2`, 기준선 재생성, micro 단가 | 스키마·검증·해시 계약 테스트, `golden/*` 갱신 기록. **좌석·프롬프트 동작 변화 0**(기본값 유지) | `[T0]` |
| **P4-1** | bake + 핫패스 0 | `BakedOntology`, `WorldState.baked`, `OrderContext.baked`, 가드 테스트 | 카탈로그 조회를 예외로 만든 채 **1,000틱 완주**, 조회 카운터 0, `state_hash` == v2 기준선 | `[T0]` |
| **P4-2** | 부대 좌석 | 좌석 모델(`harness/seat.py`), 좌석 스펙이 허용 명령 11종·`max_orders=10`·유효 20틱을 덮어쓰기, 레거시 옵트인, 봉투 `formation_id` | 1좌석 매치가 결정론적으로 재현, 호출 수 540/진영 확인, 레거시 3좌석 대조군 동작 유지 | `[T0]` |
| **P4-3** | 프롬프트 상한 | `harness/prompt_budget.py`, L0~L4, 온톨로지 요약 재작성, 공중 직사각형 인코딩 | 두 시나리오·세 좌석·5개 틱에서 **추정 ≤ 2,200** 테스트, L4 경로가 `SKIPPED`로 계상 | `[T0]` |
| **P4-4** | 라우터 | 2티어, `deadline_first`, `fixed:<tier>` 대조군, `routing.jsonl` | 라우팅 순수성·재현성, 조인 무결성, `no_tier_fits`·`prompt_over_cap` 계상 | `[T0]` |
| **P4-5** | 신용 | `harness/credit.py`, 창·분할·절단, `credit.{SIDE}.jsonl`, 재계산 | 재계산 비트 동일, 행 수 == 결정 수, 격리 화이트리스트 테스트 | `[T0]` |
| **P4-6** | 리플렉터 | 분류 14종(신용 클러스터 포함), 제안 12종, 섹션 상한 | 합성 트레이스로 각 분류 1건, 상한 초과 시 `None` | `[T0]` |
| **P4-7** | 리그·게이트 | 시즌·테이블·앵커(룰봇)·rung·`gate.json`·`pointer.json`·롤백 | fixture 시즌 1회전 결정적 재현, G-1~G-9 산식 테스트 | `[T0]` |
| **P4-8** | 실측 | 실제 모델로 시즌 1회전 + 세대 1회 진화 | C-7·C-8·C-9·C-10 수치(n·시드·비용 명기), `CG_ALLOW_REAL=1`+`CG_MAX_USD` | `[T2]` |

`P4-0`에서 `P4-8` 사이에 **코어 변경이 K-1~K-5 밖으로 늘어나면** 설계가 틀린 것이다 → §16으로 돌아온다.

---

## 14. 리스크

| # | 리스크 | 영향 | 완화 |
|---|---|---|---|
| R-8 | 자기 대전만 돌려 "강해졌다" | C-8 거짓 | 동결 앵커 + held-out(G-2·G-5) |
| R-9 | 라우팅이 "항상 deep"으로 수렴 | 비용 폭주 | `tier_entropy`·`cost_per_decision` 표 강제, G-4 |
| R-10 | 학습된 교리가 프롬프트 주입 경로 | 정보 비대칭·치팅 | N-12 규칙, 길이·절 상한, 리플렉터만 작성 |
| R-11 | 스팸·중복 명령으로 지표 게임 | 승률 왜곡 | `order_validity` 바닥(G-3), `reject_per_100` 상한 |
| R-12 | 비용 폭주 | 예산 초과 | 시즌·rung·매치 3단 예산(µUSD), 실행 전 투영 |
| R-13 | 과적합(시드 20개) | 일반화 실패 | held-out 27~46, 시나리오 2종 교차 |
| R-14 | 라우터가 시계에 의존 | T0 불가 | 순수 함수(I-2), fixture 비트 재현 |
| R-15 | 세대가 늘수록 prefix가 길어져 캐시·비용 악화 | 이득 상쇄 | **하드 상한 2,200**(I-13), G-8 |
| R-16 | 생성 코드 허용 시 실행 위험 | 보안·재현성 붕괴 | 데이터 번들만(SD-1 계열), 생성 코드는 별도 설계 |
| **R-17** | **bake가 카탈로그와 어긋난다**(컴파일 버그) | 엔진 수치가 조용히 달라짐 | `bake_hash` + 가드 테스트 + `bake(catalog)` 재계산 대조 + 리플레이 2순위 검사 |
| **R-18** | **해시 계약 v2가 구 아티팩트를 못 읽는다** | 과거 근거 상실 | `ontology.json` 스냅샷(H-5), 구 도구 보존, `hash_contract_version` 사유 분리 |
| **R-19** | **부대 좌석 통합이 반응성을 깎는다** | 승률 하락 | C-10 짝 비교, P-속도 프리셋(30틱), M-9 `cadence_shift` |
| **R-20** | **상한 압축이 결정 품질을 깎는다** | 이득 상쇄 | C-11 상한 on/off 비교, L1만으로 2,200 달성, L2·L3은 최후 |
| **R-21** | **신용이 인과로 오독된다** | 잘못된 학습 | §9.4 "가치함수 아님" 명문화, 중복 분할 공개, 교차표만 근거로 |
| **R-22** | **토큰 추정기(char/4)가 실측과 어긋난다** | 상한 위반 | `drift_alarm`, `over_cap_actual` 계상, G-8 |

---

## 15. 문서 갱신 계획 (구현 시점에 반영할 문장)

| 문서 | 추가 |
|---|---|
| `SPEC.md` §2.x | **부대 좌석**: 좌석 = 부대(제대), `seat_id`, 레거시 좌석 옵트인 |
| `SPEC.md` §3.7 | 프롬프트 하드 상한 2,200, 섹션 상한표, 압축 사다리, 실측 기준 갱신 |
| `SPEC.md` §4.2·§7.4 | 해시 계약 v2 — `ontology_hash`·`bake_hash`·검증 순서·`ontology.json` 스냅샷 |
| `SPEC.md` §8.5 규칙 4 | 비용 정밀도 **1e-6 USD**(micro), milli는 표시용 파생 |
| `SPEC.md` §8.6 | 리그·시즌 지표 — `routing`·`credit`·`prompt_budget` 키, 앵커·held-out 규칙 |
| `SPEC.md` §6.9 | "번들 어댑터 계약" — `bundle:ID` 선택자, 좌석, 티어, 라우팅 로그, 소비 보고 |
| `SPEC.md` §10 Phase 4 | §13의 P4-0~P4-8 표 |
| `SPEC.md` §11.2 | Q-9~Q-13(사용자 확정값: SD-1~SD-8) |
| `AGENTS.md` §2 | **N-21** 번들은 데이터다(코드 생성 금지) · **N-22** 라우터는 순수 함수 · **N-23** 학습은 코어·시나리오·카탈로그·밸런스·평가 시드·단가·신용 가중치·프롬프트 상한을 건드리지 않는다 · **N-24** 세대 채택에는 게이트 증거가 필요하다 · **N-25** 핫패스는 카탈로그를 조회하지 않는다(BakedOntology만) · **N-26** 프롬프트는 상한을 넘겨 나가지 않는다 |
| `AGENTS.md` §4 | import-linter 계약 2개: `agents.league.router` → `time·random·os·httpx·openai` 금지, `core.tick·core.units·core.orders` → `core.ontology` **조회 함수** 금지(bake만 허용) |
| `BALANCE.md` | 해시 계약 v2 기준선 갱신 기록(갱신 전후 `golden/*` 해시) |
| `.env.example` | 티어별 이름(§부록 A) + `CG_PROMPT_CAP_TOKENS=2200` |

---

## 16. 결정 사항

### 16.1 확정 (사용자, 2026-12-15)

| # | 결정 | 근거 |
|---|---|---|
| **SD-1** | **참가·지휘 단위는 부대(제대)**. `BATTALION` 좌석은 기본 폐지하고 부대 좌석으로 통합(레거시 옵트인만) | "사람은 개개인보다 부대단위로 추상화", "부대장은 이제 의미 없지않을까" |
| **SD-2** | **`step()` 핫패스에서 온톨로지 조회 0.** 매치 시작 bake, 정수 참조만 | "엔진 핫패스에서 온톨로지 조회 금지" |
| **SD-3** | **`ontology_hash`를 `state_hash`·`manifest.json`·리플레이 검증 계약에 포함**(계약 v2) | "결정론 해시계약에 온톨로지 포함" |
| **SD-4** | **프롬프트 하드 상한 2,200 토큰**(전 섹션 합), 섹션 상한 + 압축 사다리 + 초과 시 호출 안 함 | "프롬프트 토큰 폭발 방지", 예시값 2,200 |
| **SD-5** | **결정 단위 텔레메트리 신용 할당**(+150/+300틱 창, `credit_milli`)을 리플렉터·게이트의 근거·순위로 사용 | "승패 말고 의사결정 단위 텔레메트리로 신용할당" |
| **SD-6** | **고정 앵커 승격 게이트** — 앵커 2종 시즌 동결, paired 승률 −3%p 이내, held-out 시드, ASHA rung, 사람 승인 + 롤백 | "자가수정에 대한 승격게이트를 두고 고정 기준선 유지" |
| **SD-7** | **비용 정밀도 1e-6 USD**(`cost_usd_micro`, `PriceCard.usd_micro_per_1k_*`), milli는 표시용 파생 | "너가 방금 얘기한 모델 비용 동의해" |
| **SD-8** | **명목 데드라인 = 실효 데드라인** — 스냅샷 유효기간을 좌석 데드라인에서 유도(v0.1 DQ-5 소멸) | SD-1의 필연(좌석이 바뀌면 1,000/1,500 불일치가 의미를 잃는다) |

### 16.2 남은 결정 (구현 전 필요, 간결)

| # | 질문 | 옵션 | 추천 | 바뀌는 것 |
|---|---|---|---|---|
| **DQ-1** | 부대 좌석 cadence·`max_orders` 기본값 | 30 / **50** / 75 · 8 / **10** / 12 | **50 · 10** | 호출량(900/540/360), 반응성, 비용 |
| **DQ-2** | **코어 계약 변경 5건(K-1~K-5) 승인** | 승인 / 축소 | **승인** | 해시 계약 v2, 기준선 1회 갱신, P4-0 범위 |
| **DQ-3** | 신용 창·가중치 | 150/300·현 표 / 다른 값 | **현 표** | 학습 신호의 성질(바꾸면 새 시즌) |
| **DQ-4** | 학습이 건드리는 범위 (v0.1 DQ-1) | (A) 플레이북만 (B) + 선언적 임계값·하네스 파라미터 (C) + 생성 코드 | **B** | 라우팅이 실제로 학습되는지 |
| **DQ-5** | 진화 실행 주체 (v0.1 DQ-2) | (A) 시즌 후 배치 + 사람 승인 (B) 무인 | **A**(SD-6과 정합) | 비용·품질 통제 |
| **DQ-6** | 기억의 범위 (v0.1 DQ-6) | (A) 시나리오 귀속 (B) 전역 | **A** | 과적합 위험 |
| **DQ-7** | 키 규약 `CG_{SIDE}_{TIER}_LLM_*` (v0.1 DQ-8) | 승인 / 보류 | 승인 요청 | 티어별 모델 분리(기본은 공유) |
| **DQ-8** | 첫 시즌 규모·예산 (v0.1 DQ-9) | n=10·앵커 2·$3 / n=20·$6 | **n=10·$3** | 첫 실측 비용 |
| **DQ-9** | 웹 노출 (v0.1 DQ-10) | (A) 리그 표·티어 분포·신용 히트맵 (B) CLI·MD만 | **B 먼저** | 화면 작업 시점 |

---

## 부록 A. `bundle.toml` v0.2 예시

```toml
# league/agents/blue-anvil/g000/bundle.toml
id = "blue-anvil"
label = "Blue Anvil — 부대 단일 지휘, 정밀 사격"
generation = 0
playbook = "playbook.md"
memory = "memory.jsonl"
stats = "stats.json"

[prompt]
language = "en"                 # SPEC 설계 결정 D-8(프롬프트 언어): 영어 프롬프트 + 한국어 지명
variant = "formation-v1"
max_prompt_tokens = 2200        # 하드 상한. 로드 시 검증(G-1)

[[seat]]
role = "COMMANDER"              # 부대 좌석(프로토콜 역할은 유지)
per = "formation"               # 제대 수만큼 생성
cadence_ticks = 50
deadline_ms = 2000
max_orders = 10
tiers = ["fast", "deep"]        # 선호 순서. 라우터가 데드라인에 따라 뒤집는다

[legacy]
seats = []                      # ["BATTALION","SORTIE"] 로 켜면 대조군

[tier.fast]
model_env = "CG_BLUE_FAST_LLM_MODEL"       # 값은 .env, 이름만 여기 (N-13)
max_output_tokens = 400
temperature = 0.1
timeout_ms = 1800

[tier.deep]
model_env = "CG_BLUE_DEEP_LLM_MODEL"
max_output_tokens = 700
temperature = 0.2
timeout_ms = 2000                          # 좌석 데드라인 이하만 허용
structured_mode = "json_object"

[routing]
policy = "deadline_first"
safety_ms = 250
min_margin_ms = 150
deep_min_urgency = 3
escalate_after_timeouts = 2

[routing.urgency]
comms_severed = 3
msr_degraded = 3
objective_lost = 3
contact_within_3 = 2
no_orders_last_2 = 1
intent_age_over_450 = 1
```

검증 규칙(로드 시): 티어 이름 중복 금지, `timeout_ms ≤ deadline_ms`, `tiers` 비어 있지 않음, `model`/`model_env` 중 최소 1개, `cadence_ticks ≥ 10`, `deadline_ms ≤ cadence_ticks × 100`, 섹션 상한(§7.1), 금지 문자열(적 텍스트·지시문 인용) 없음, `max_prompt_tokens ≤ 2200`.

## 부록 B. `routing.jsonl`과 `orders.jsonl` 조인

```text
routing.jsonl  : {tick, side, seat_id, role, formation_id, decision_seq, order_ids:[...], chosen_tier, ...}
orders.jsonl   : {tick, status, reason, detail, source, reidentified, order:{order_id, side, issuer, ...}}
JOIN           : routing.order_ids ⊆ orders.order.order_id (같은 tick·side)
```

`[T0]` 검사: routing 행의 모든 `order_id`가 같은 (tick, side) orders 행에 존재하고, `chosen_tier == "none"`이면 `order_ids`가 비어 있다. `decision_seq`는 `(match, side, seat_id)`별 단조 증가다.

## 부록 C. `credit.{SIDE}.jsonl` 한 행

```json
{"match_id":"m-2026-12-15T18-00-blue-vs-anvil","side":"BLUE","seat_id":"BLUE:BLU-FMN-01",
 "formation_id":"BLU-FMN-01","decision_seq":118,"tick":1950,"tier":"fast","status":"OK",
 "issued":6,"accepted":6,"rejected_by_reason":{},"order_ids":["ord-001950-000"],
 "window_short":[1950,2100],"window_long":[1950,2250],"truncated":false,"overlap_share":1,
 "own_strength_open":12000,"own_strength_lost":240,"enemy_units_destroyed_in_contact":1,
 "objective_holder_changes":{"OBJ-RG-02":1},"msr_integrity_open":820,"msr_integrity_close":860,
 "linked_units_open":12,"linked_units_close":12,"validity_permille":1000,
 "deadline_margin_ms":1130,"late":0,
 "credit_milli_short":118,"credit_milli_long":64,"credit_milli":96}
```

## 부록 D. 카탈로그 → bake → 해시 (계약 스케치)

```python
# core/bake.py (계약 스케치 — 구현 아님)
BAKE_VERSION = 1

@dataclass(frozen=True)
class BakedOntology:
    ontology_hash: str          # catalog.catalog_hash()
    bake_hash: str              # 이 객체의 정수 배열 지문
    unit_index: Mapping[str, int]
    capability_index: Mapping[str, int]
    band_index: Mapping[str, int]
    sensor_range: tuple[int, ...]
    base_power: tuple[int, ...]
    speed_milli: tuple[int, ...]
    capability_mask: tuple[int, ...]
    order_kind_mask: tuple[int, ...]
    range_flat: tuple[int, ...]        # [unit][cap][band] 평탄화
    effectiveness_flat: tuple[int, ...]
    ammo_cost_flat: tuple[int, ...]
    damage_flat: tuple[int, ...]
    weapon_index: tuple[int, ...]
    naval: tuple[int, int, int]        # range, damage, gunline_x
    msr_repair: tuple[int, int]
    jamming: tuple[int, int]

    def reach(self, unit_kind: int, capability: int, band: int) -> int: ...   # O(1)

def bake(catalog: OntologyCatalog) -> BakedOntology: ...    # 순수 + 메모이즈
```

```python
# core/world.py (해시 계약 v2 스케치)
HASH_CONTRACT_VERSION = 2

def state_hash(self) -> str:
    payload = self.model_dump(mode="json", exclude={"ontology", "baked"})
    payload["ontology_hash"] = self.ontology_hash
    payload["bake_hash"] = self.bake_hash
    payload["hash_contract_version"] = HASH_CONTRACT_VERSION
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.blake2b(blob.encode(), digest_size=12).hexdigest()
```

## 부록 E. 측정 재현 명령

```bash
# 이 문서의 수치는 아래로 재현한다(2026-12-15, seed 7)
uv run python - <<'PY'
from commandgrid.scenarios.east_coast import build_beachhead_scenario as b
from commandgrid.core.tick import step
from commandgrid.core.snapshot import build_snapshot
from commandgrid.agents.llm import build_static_prefix
import time, json
w = b(7)
print("units", len(w.units), "formations", len(w.formations))
print("state bytes", len(w.canonical_json()), "ontology bytes", len(w.ontology.canonical_json()))
t=time.perf_counter();  [step(w, ()) for _ in range(50)]
print("step ms", (time.perf_counter()-t)*1000/50)
t=time.perf_counter();  [w.state_hash() for _ in range(20)]
print("hash ms", (time.perf_counter()-t)*1000/20)
s = build_snapshot(w, "BLUE", "COMMANDER")
p = build_static_prefix(side="BLUE", role="COMMANDER", max_orders=s.max_orders, ontology=w.ontology)
print("prefix tok", len(p)//4, "ontology tok", len(w.ontology.brief())//4, "payload tok", len(s.payload())//4)
PY
```

## 부록 F. 근거 색인 (현행 코드)

| 주장 | 위치 |
|---|---|
| 진영 = `AgentSpec` 두 개 | `src/commandgrid/harness/runner.py` `AgentSpec`, `SideSpec` |
| 좌석 3개/진영, 소티가 사령관 어댑터 재사용 | `MatchRunner._build_slots` |
| 부대장 좌석이 첫 제대에만 묶인다 | `MatchRunner._formation_of` |
| 역할별 허용 명령(중복 3종) | `core/snapshot.py` `_role_orders` |
| 역할별 명령 상한 | `core/orders.py` `max_orders_for` |
| 한 틱에 한 유닛에 여러 태스크가 적용되고 마지막이 이긴다 | `core/tick.py` `_apply_order` |
| 스냅샷 유효기간 150/10틱 | `core/snapshot.py` `build_snapshot` |
| 실효 데드라인 = min(유효기간, 슬롯 데드라인) | `harness/scheduler.py` `collect` |
| 온톨로지 조회가 선형 탐색 | `core/ontology.py` `unit_type`, `weapon`, `terrain_modifier` |
| 상태 해시가 카탈로그를 포함 | `core/world.py` `OntologyCatalog` 필드 + `state_hash` |
| 카탈로그 지문이 manifest·검증에 이미 있다 | `harness/runner.py` `catalog_hash`, `harness/replay.py` `verify_replay` |
| 리플레이가 코드에서 세계를 재구성 | `harness/replay.py` `load_timeline` → `MatchConfig.to_world` |
| prefix ≈1,132 토큰, 온톨로지 요약 포함 | `agents/llm.py` `build_static_prefix`, SPEC §3.7 |
| 공중 스냅샷 셀 나열 | `core/snapshot.py` `_air_view` → `AirView.own_airspace` |
| 비용 정밀도 1/1000 USD | `harness/budget.py` `PriceCard.cost_milli`, SPEC §8.5 규칙 4 |
| 결정 상태 4종 | `harness/scheduler.py` `DecisionStatus` |
| 거부 사유 16종, `SCOPE_VIOLATION` 존재 | `core/orders.py` `RejectReason`, `validate_order` |
| 해시 기록 간격 100틱, 앵커 600틱 | `harness/artifacts.py` `HASH_INTERVAL_TICKS`, `harness/replay.py` `ANCHOR_EVERY_TICKS` |
| 진화·아카이브 원리 | `projects/topoforge/SPEC.md` §5.4·§5.6.1·§5.8·§5.10·§5.11 |
