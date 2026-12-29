# CommandGrid

100 ms 결정론적 틱으로 육군 작전 단위 전투를 돌리는 **실시간 C2 워게임**이자, 그 위에 룰봇·LLM 지휘
에이전트를 교체해 꽂을 수 있는 **모델 비의존 벤치마크**다. **부대·장비의 지휘와 작전 조작은 AI
에이전트(`TOC-C2`)가 진영당 하나로 전담**하고, **사람(오퍼레이터)은 부대를 직접 조종하지 않는다** —
시나리오 변수(제한 구역·승인 정책 `A-0`/`A-1`/`A-2`·예산·라우팅 설정)와 **COA 승인 큐**(승인·기각·
수정)로만 개입한다.

| 문서 | 내용 |
|---|---|
| [`SPEC.md`](./SPEC.md) | 제품·전투·프로토콜 계약 (실행 검증된 도메인 코드 포함) |
| [`AGENTS.md`](./AGENTS.md) | 코딩 규칙·검증 규율·로드맵·PR 규칙 |
| [`BALANCE.md`](./BALANCE.md) | 밸런스 계수 변경 기록 (P1-8 게이트 근거·측정값) |
| `design/VERIFICATION.md` | Phase 0 계약 검증 기록 (20/20 통과) |
| `src/commandgrid/` | 실행 코드 — 코어·시나리오·룰봇(1-A) + 하네스·서버·CLI(1-B-1) + LLM 어댑터(Phase 2) + 온톨로지 카탈로그(PR #6) + 작전 분석 계층 `evals/opeval/`(리플렉터 P4-7 · 시즌·평가표·게이트 P4-8) |
| `opeval/` | 번들 세대(`agents/{id}/generations/gNNN`)·시나리오 심판(`scenarios/*/moe.toml`)·시즌(`seasons/`) — 데이터다(N-21) |
| `src/commandgrid/data/ontology.json` | 병종·무기·능력·상성·제약 카탈로그 (엔진 수치의 출처, `core/bake.py`가 컴파일) |
| `docs/design/self-evolving-agent-league.md` | Phase 4 설계서 v0.3 (단일 C2·COP·COA·MOE·게이트) |
| `web/` | TypeScript + Canvas 2D **오퍼레이터 콘솔** — COP 지도·COA·승인 큐·지침/잠금·결정 감사·MOE 시계열 (P4-9) |
| [`LICENSE`](./LICENSE) | MIT |

## 현재 상태 (Phase 1 완료 · Phase 2/3 T0 구조 완료 · Phase 4 P4-0~P4-9 T0 완료 + P4-10 실측 1회전 실행)

> **"완료"의 범위(SPEC §10과 동일 기준)** — 이 저장소의 "완료"는 단계별로 다르다.
> - **Phase 1**: 완료(코어·하네스·서버·웹·리플레이 `[T0]` 및 P1-8 밸런스 n=20 BLUE 승률 0.50 통과 — 단 평균 종료가 45분 미만 전멸이라 장시간 균형은 미검증).
> - **Phase 2**: **T0 구조만 완료**(LLM 어댑터·cadence·예산·폴백 계상). SPEC §10 기준 **P2-4**(fallback ≥ 0.90)·**P2-5**(override ≥ 0.6)·**P2-7**(모델 교체)은 **실측 `[T2]` 없음**, **P2-6**(공병 MSR 복구·SAM 격추·SEAD 순서)은 **미구현**이다.
> - **Phase 3**: **T0 구조·진영 스왑·리포트 완료**. **P3-2** 실측 **n≥20은 미실행**(실측 n=4 게이트까지), **P3-3**은 `comms_resilience`·`friendly_fire_rate`가 **미측정**이다.
> - **Phase 4**: **P4-0~P4-9는 `[T0]` 구조 완료**. **P4-10**은 SPEC §10 표에서 "실 모델 시즌 1회전 + 진화 1회 실행" 단계로 완료 표기돼 있으나, **계약 사다리 `5→15→20`은 미달(`n = 1`)·승격 0회·대조군 0·C-7~C-13 미증명**이다(#23).

- 코어 엔진(`core/`), 시나리오(`scenarios/`), 룰봇(`agents/rulebot.py`) — Phase 1-A.
- 룰봇 n=20 밸런스 게이트 통과: BLUE 승률 0.50 (`evals/balance.json`).
- **하네스(`harness/`)** — 실시간·가속 틱 클록, cadence·데드라인 스케줄러(진영당 `TOC-C2` 1좌석),
  모멘트 라우팅·명령 판정, **COA 승인 큐**, 예산 추적, 결정 단위 신용, `runs/{id}/` 진영별 아티팩트,
  `ReplayPlayer`(스크러빙)·리플레이 해시 검증. **부대 지휘는 AI가 소유**하고 오퍼레이터 개입은 승인
  큐로만 들어온다 — 승인은 부대를 잠그지 않는다(직권 지휘가 아니다).
- **서버(`server/`)** — FastAPI REST + WebSocket 스트림(전체 1 Hz·델타 10 Hz·이벤트),
  정적 지도(`/matches/{id}/map`), `web/dist` 정적 서빙, 리플레이 앱(`/replay/*`).
- **웹(`web/`)** — **오퍼레이터 콘솔**(P4-9). COP 지도(지형·MSR·목표·부대·접촉·항공·ROE 제한 구역),
  COA 패널(의도·작전 항목·근거·리스크·기대 MOE — 근거 id를 누르면 지도가 강조), 승인 큐(승인/수정/기각
  + 사유 코드), 지침·잠금, 결정 감사 추적, MOE 시계열. 점수판은 없다. 부대 직접 조종(이동/공격/…/잠금)은
  **레거시 3좌석 대조군용 접이식 패널**로 옮겼다(그 패널을 열어야 직권 지휘가 켜진다) — 사람은 부대를
  조종하지 않고 변수와 승인으로 개입한다.
  프레임워크 없음, 규칙 계산 없음(N-18).
- **온톨로지 카탈로그(`core/ontology.py` + `data/ontology.json`)** — 병종·무기·능력·상성·제약이
  데이터다. 엔진은 병종 이름이 아니라 **능력**(`DIRECT_FIRE`, `INDIRECT_FIRE`, `JAMMING`,
  `AIR_DEFENSE`, `MSR_REPAIR`, `SPOTTER`, …)으로 판정하고, 사거리·전투력·기동·관측을 카탈로그에서
  읽는다. 카탈로그 지문이 상태 해시에 들어가 데이터 변경이 리플레이 회귀를 만든다. LLM 정적
  prefix에 카탈로그 요약이 들어가 모델이 `WRONG_PLATFORM`·`OUT_OF_RANGE`를 덜 낸다.
- **두 번째 시나리오(`sc-ridge-defense-01` 「산악 능선 방어전」)** — 같은 카탈로그·같은 엔진으로
  방향을 뒤집은 전장. 엔진에 시나리오별 분기가 없다는 증거다.
- **P4-0 코어 계약(PR #8)** — 지휘 에이전트 자가성장(Phase 4)의 첫 단계. 세 가지 계약을 먼저 세웠다.
  - **`core/bake.py`** — 카탈로그를 교전 시작에 **한 번** 컴파일한 정수 테이블(`BakedOntology`).
    `step()`·명령 판정·관측 판정은 카탈로그를 조회하지 않고 이 테이블만 읽는다(I-11). 강제는
    **bake 가드 테스트**: 카탈로그 조회 메서드를 전부 예외로 만든 채 1,000틱 + 판정 200건을 완주한다.
    실측 조회 수 **522/틱 → 0**, `step()` 0.90 → 0.80 ms, `state_hash()` 1.46 → 1.29 ms.
  - **해시 계약 v2** — `state_hash` 입력이 상태 본문 + `ontology_hash` + `bake_hash` +
    `hash_contract_version=2`이다. 카탈로그 본문(약 8 KB)은 해시 입력에서 빠져 해시 입력이 75.8 KB →
    67.8 KB로 줄었다. 교전 아티팩트는 `runs/{id}/ontology.json`에 **자기 카탈로그 원문**을 남기고,
    `verify_replay`는 ① 계약 버전 → ② `ontology_hash` → ③ `bake_hash` → ④ 해시 체인 순으로
    **사유를 분리해** 검증한다.
  - **micro-USD(SD-7)** — 비용 정밀도를 1e-6 USD로 올렸다(`cost_usd_micro`, `price_usd_micro_per_1k_*`).
    $0.14/M 모델(140 µUSD/1k)이 밀리 단위에서 0으로 접히던 문제가 사라졌다. `cost_usd_milli`는 표시용
    파생값으로 남긴다.
  - 좌석 스펙 오버라이드 경로(`allowed_orders`·`max_orders`≤12·`valid_ticks`)를 열되 **기본값은 그대로**
    — 단일 C2 좌석(P4-2)이 이 경로를 쓴다. 해시 기준선(`golden/*.json`)은 계약 v2로 한 번 갱신했다.
- **P4-1 bake 핫패스 0** — P4-0이 세운 계약에 **증거를 고정**했다. 코어 변경 0.
  - **조회 카운터 0** — 조회 경로 21종과 bake 진입점을 세는 래퍼로 감싼 채 1,000틱·판정 200건·관측
    전 경로(2진영 × 3역할)를 돌려 카운터가 **0**임을 확인한다. 계측기가 꺼져서 0이 나오는 일이 없도록
    계측기 자체를 검증하는 테스트가 같이 있다.
  - **원문 접근 경계** — `world.ontology`를 읽는 코드는 경계 계층(`agents/`·`harness/`·`server/`·
    `scenarios/`)과 `core/`의 전달·바인딩 3파일(`world.py`·`snapshot.py`·`orders.py`)뿐임을 AST로
    고정한다. 핫패스(`tick`·`units`·`air`·`comms`·`supply`)가 원문을 읽으면 테스트가 깨진다.
- **LLM 어댑터(`agents/llm.py`)** — `AsyncOpenAI(base_url, api_key)` 하나로 **OpenAI 호환이면
  무엇이든** 설정만 바꿔 꽂는다(D-4). 코드에 제공자 이름은 없다. 정적 prefix는 경기 내내 바이트가
  같아 prompt caching이 히트하고, 응답 형식이 깨지면 1회 재요청, 데드라인을 넘기면 그 관측만
  버린다(엔진은 기다리지 않는다). 토큰·캐시 히트·비용·지연·폐기 수가 `metrics.json`에 남는다.

- **P4-2 단일 C2 좌석** — 지휘를 **진영당 한 좌석**(`seat_id="BLUE:TOC-C2"`, 프로토콜 `role="COMMANDER"`)으로
  접었다(N-27). 그 좌석은 COP 전체(`formation_id=None`)를 보고 **11종 명령·`max_orders=12`·유효 20틱**
  을 좌석 스펙으로 덮어쓰며(P4-0의 오버라이드 경로 재사용, 코어 변경 0), **cadence 50(5초)·
  데드라인 2,000 ms**로 돈다. 호출 수는 45분(27,000틱) **540회/진영**, 10분(6,000틱) **120회/진영**이다.
  - **`harness/seat.py`** — `SeatSpec`·`seats_for(mode)`. 기본은 `c2`(1좌석), `legacy`는 3좌석 대조군이다
    (`--seat-mode legacy`). `manifest.agents[].seat_id`와 `metrics.seats`(좌석별 호출 수)가 근거를 남긴다.
  - **`harness/fallback.py`** — 좌석이 하나면 실패 지점도 하나다. 타임아웃·어댑터 오류 **3연속**,
    예산 소진에서 **순수·결정론** 기본 태스크(목표 인근 `defend`, MSR `SEVERED`면 보급 `resupply`,
    나머지 `hold`)가 지휘를 이어받는다. 폴백 결정은 `Decision.fallback`으로 표시하고 `metrics.fallback`에
    분리해 센다 — 모델 결정으로 세지 않는다(모의 성공 금지, 설계 §4.11).
  - **레거시 3좌석 대조군** — `seat_mode="legacy"`는 P4-2 이전과 **같은 해시·같은 호출 수**를 낸다
    (600틱 두 시나리오·27,000틱 교전을 고정값으로 백지화: `tests/integration/test_legacy_seats.py`).
  - `RuleBot`은 좌석 스펙으로 분기한다 — 통합 좌석에서는 한 관측으로 기동·화력·소티·전자전을 함께
    내고(`move`·`jam`·`hold`까지), 레거시 역할 분기는 그대로 남겼다.

- **P4-3 프롬프트 하드 상한 2,200** — 프롬프트는 상한을 넘겨 나가지 않는다(N-26). 상한을 넘으면 자르고,
  다 잘라도 넘으면 **호출하지 않는다**(`SKIPPED` + `reason=prompt_over_cap`). v0.1은 두 시나리오 모두
  상한을 넘고 있었다(east 2,529 · ridge 2,369 토큰).
  - **`harness/prompt_budget.py`** — 섹션 조립 · 토큰 추정(`ceil(utf8_bytes/4)`, 한국어를 문자 수로
    세면 과소평가된다) · 압축 사다리 **L0 → L1d → L2 → L3 → L4**. 각 단계는 실제 조립한 바이트로 다시
    재고, 줄지 않으면 기록하지 않는다. L4는 정직한 포기다.
  - **온톨로지 요약 재작성(L0)** — 344 → **163** 토큰. 병종마다 적던 `power`(엔진 판정용)를 빼고,
    무기 7줄을 **능력→표적 영역 1줄** + **상성 1줄**로 접었다. SYSTEM도 787 → **676**(문장 압축).
  - **payload 압축(L1a·L1c·L1d)** — 공중 영역 50셀 → **직사각형 런 1개**, 섹터 `{x,y}` → `[x,y]`,
    유닛 행 → **열 지향 표**(`fields`+`rows`, 공통 열은 `constant`). 시작 payload 1,398 → **761**.
  - **실측(양 진영·틱 0/500/1,500/3,000)** — east **1,644~2,020**, ridge **1,660~2,091** — 전부 2,200 아래다
    (`tests/unit/test_prompt_sections.py`). 상한을 낮춘 매치에서 `SKIPPED`·폴백·`metrics.prompt_budget`
    계상을 확인한다(`tests/integration/test_prompt_budget_match.py`).

- **P4-4 모멘트 라우터** — 매 지휘 관측이 **긴급도**(통신 두절·보급로 손상·목표 상실·근접 접촉·
  무명령·의도 노후화·직전 기각)와 **데드라인 여유**·잔여 예산을 정수로 접어 `fast`/`deep`을 고른다
  (설계 §8). 라우터는 **순수 함수**이고(import 계약으로 강제, N-22), 결정마다 근거·여유·비용이
  `runs/{id}/routing.jsonl` 한 행에 남는다.
  - **`agents/league/router.py`** — `RouterContext` → `TierPlan`. 사유 7종(`fast_prior_fits`·
    `deep_urgency`·`escalate_after_timeout`·`budget_guard`·`no_tier_fits`·`prompt_over_cap`·`fixed`),
    최근 두 번 `deep`이면 임계−1에서 유지(진동 방지).
  - **티어 슬롯** — 좌석마다 두 어댑터. 모델은 `[side.BLUE.tiers.fast]` 또는 환경변수 이름 규격
    `CG_{SIDE}_{FAST|DEEP}_LLM_*` → 진영 공통 → 전역 순. 지연 사전은 경기 시작에 동결(기본 fast 60%·
    deep 95%, 측정 p95로 재보정), 예산이 모자라면 `deep`을 빼고 사유를 `budget_guard`로 남긴다.
  - **정직한 계상** — 후보 티어가 없으면 부르지 않고 `SKIPPED`/`no_tier_fits`(폴백은 성과 분모 제외),
    L4는 `prompt_over_cap`, `chosen_tier="none"`이면 `order_ids`가 비어 있다. `metrics.routing`에
    티어 비율·엔트로피·`escalate_rate`·여유 분포·티어별 타임아웃/비용을 남긴다.
  - **검증** — `cg replay routing <run>`(라우팅·명령·신용 조인), `cg replay credit <run>`(라우팅 행으로
    결정 경계를 되살려 `credit.{SIDE}.jsonl`을 **재계산**하고 바이트 비교 — §9.6이 미뤄 둔 경로).
  - **실측(T0, 룰봇 1,200틱·seed 7, 사전 300/900 ms)** — 결정 48 = 라우팅 행 48, fast 22 / deep 26
    (`deep_urgency` 26), `escalate_rate` 0.54, 여유 p50 850 ms. 4,293틱 판은 172 = 172, fast 30 /
    deep 142. 같은 시드 두 판의 라우팅 결정 다이제스트와 신용 행이 동일하고, 재계산이 저장 바이트와
    일치한다. `fixed:deep` 대조군은 48/48 `deep`.

- **P4-5 결정 단위 신용** — 승패 1비트 대신 **결정 직후 창**의 국지 델타로 신용을 낸다(설계 §9, F-5).
  가치함수가 아니라 **순위·근거 신호**다.
  - **`harness/credit.py`** — 결정마다 `+150`/`+300`틱 창을 열고, 교환·목표·보급·통신·유효명령률·지연을
    정수 `credit_milli`(∈[-1000, 1000])로 접는다. 창이 겹치면 **균등 분할**하고, 교전 종료로 잘리면
    `truncated`로 남겨 집계에서 뺀다. `tick < 300`은 워밍업으로 집계에서만 뺀다.
  - **정직한 계상** — `issued=0` 결정은 남의 성과를 받지 않고(교환·목표 항 0, `validity_milli` 0),
    `SKIPPED`·`TIMEOUT`도 행을 남긴다(행 수 == 결정 수). 상대 손실의 **크기**는 읽지 않고 접촉 기반
    확인 격추 수만 센다(§9.5).
  - **아티팩트** — `runs/{id}/credit.BLUE.jsonl`·`credit.RED.jsonl`(진영별 투영, §9.6)과
    `metrics.credit`(평균·p10/p50/p90·상태/티어별·표본·제외 수·sha256). 결정 행에는 프롬프트 추정
    토큰·토큰·비용(µUSD)을 싣고 **벽시계 지연은 싣지 않는다** — 같은 시드 두 판이 바이트 수준으로 같다.
  - **승패 역전** — 패배한 판에도 좋은 결정은 양수, 승리한 판에도 나쁜 결정은 음수다. 같은 델타에
    승자만 뒤집은 두 장부가 같은 행을 내는 것을 단위 테스트로 고정했다(`tests/unit/test_harness_credit.py`).

- **P4-6 COA 봉투 · 승인 큐** — 지휘 결정을 **코스 오브 액션 하나**로 구조화하고, 고영향 작전은
  오퍼레이터 승인 없이 엔진에 닿지 않게 한다(설계 §4.3·§4.4, N-28·N-29, SD-10).
  - **`agents/league/coa.py`** — `coa_id`·의도·작전목록·근거·리스크·기대 MOE·승인요구. 근거는 COP·
    baked에 **실재하는 참조**여야 하고(없는 ref는 그 근거만 버리고 `dropped_rationale`에 센다),
    승인 요구는 에이전트가 **올릴 수만** 있다. 명령 상한 초과는 우선순위가 낮은 항부터 자르고,
    같은 부대 중복 명령은 마지막 것만 남긴다. 명령 배열만 오는 응답도 받는다(전환기 호환).
  - **`harness/approval.py`** — 트리거 6종(제한 구역 화력·소티·재밍·제대 철수·예비대 투입·우선순위
    변경), 정책 `A-0`(모두 승인)/`A-1`(자동+사후 검토)/`A-2`(고영향만, 기본), 보류 항은 60틱 뒤
    `EXPIRED`(또는 `on_timeout="auto_approve"`면 실행). **미보류 항은 같은 틱에 실행**된다(I-15).
  - **아티팩트** — `runs/{id}/coa.BLUE.jsonl`·`coa.RED.jsonl`(결정별 봉투 + 검증 결과),
    `operator.jsonl`(승인·기각·수정·만료·사후 검토·통보 감사). `routing.jsonl` 행에 `coa_id`·
    `coa_rationale`·`approval_required`·`approval_held`가 붙고, `RouterContext.approval_pending`이
    **실제 보류 수**로 연결된다 — 승인 대기 중에는 라우터가 `deep`로 올리지 않는다.
  - **개입 경로** — `GET /matches/{id}/coa`(최신 COA·큐), `POST /matches/{id}/approval`(approve·
    reject·modify), `cg replay approval runs/{id}`(감사 행 수 일치 검증). 승인된 항은 `issuer=HUMAN`·
    `priority=0`으로 주입되지만 **부대를 잠그지 않는다** — 승인은 직권 지휘가 아니다.
  - **실측(T0, 룰봇 1,200틱·seed 7)** — 기본값(게이트 꺼짐)은 종전과 같고(`cf5811e05e6f`),
    A-1은 보류 0·사후 검토 26건으로 **해시가 동일**하다. A-2는 action 482 중 59 보류·59 만료
    (오퍼레이터 없음), A-0는 504 전부 보류되어 수락 0. 같은 시드 두 판의 `coa`·`operator` 파일은
    바이트 동일하다. **기본값은 꺼짐** — 켜면 룰봇 기준선의 수락 수·해시가 바뀌기 때문이다(SPEC §12.10).

- **P4-7 리플렉터** — 교전이 끝나면 진영별 아티팩트만 읽어 **결정론적으로 실패를 분류**하고(17종),
  그 실패를 겨냥한 **개선 제안**을 낸다(17종, `proposals.jsonl`). 승패 1비트 대신 판단 단위로 고친다.
  - **`evals/opeval/reflector.py`** — `credit.{SIDE}`·`coa.{SIDE}`·`orders.{SIDE}`·`events.{SIDE}`와
    자기 진영 행만 남긴 `routing.jsonl`·`operator.jsonl`이 입력이다. 전체 `orders.jsonl`·
    `events.jsonl`·상대 투영 파일은 **경로 화이트리스트가 거부**한다(I-6, 정보 격리).
  - **분류 17종** — 타임아웃(계획/어댑터)·스키마 폐기 · 거부 사유 5종(사거리·플랫폼·통신·잠금·중복) ·
    무명령 · 의도 미기재 · 보급로 방치 · 소티 손실 · 티어 불일치 · 신용 음수 군집 · 기각 반복 ·
    **승인 만료** · **근거 미검증**. 판정은 정수 임계값 비교이고 LLM 판정이 아니다.
  - **제안 17종** — 티어 추가 · 타임아웃/출력/임계값/cadence/`max_orders`/승인 정책 조정 ·
    플레이북 절 교정(M-5~M-8) · 지연 사전 재보정 · 스키마 재시도 문구 · 기억 정리 · 프롬프트 배분 ·
    근거 규율. 모든 제안은 `evidence`에 표본 수와 **신용 하위 5건**을 싣고, 상한(절 240·절당 2패치·
    세대당 3패치·SYSTEM 750·총합 2,200·티어 2·출력 200·`max_orders` 6..12)을 넘으면 **`None`**이다 —
    상한을 올려 "예산 준수"를 만드는 경로가 없다(N-23).
  - **검증(T0)** — 합성 트레이스로 분류 17/17·연산 17/17, 정상 트레이스 오탐 0, 상한 초과 `None`,
    상대 진영 파일 미요청, 같은 입력 같은 다이제스트(`tests/unit/test_opeval_reflector.py`).

- **P4-8 작전 평가 · 승격 게이트** — 세대를 채택하는 절차를 **고정 앵커 대비 짝 비교**로 고정한다
  (설계 §10.6·§11, SD-6). 자기 대전 성과는 증거가 아니다(레드퀸). 현재 판정은 `gate.json`의 G-1~G-13(13개)이고,
  승격은 사람이 한다 — 코드는 게이트 증거 없이는 포인터를 옮기지 않는다.
  - **`evals/opeval/bundle.py`** — `bundle.toml`+`playbook.md`+`memory.jsonl`을 **데이터**로 읽어
    부록 A 규칙(좌석 1개·`max_orders ≤ 12`·`timeout ≤ deadline`·섹션 상한·금지 문자열)을 검증하고
    `bundle_hash`(16자)로 세대를 식별한다. 제안은 후보 세대(`gNNN-cand-k`)로 **적용하거나 이유를 남겨
    거부**한다(프롬프트 SYSTEM 문구 교체는 조립기가 아직 읽지 않으므로 거부 — 무동작을 "학습"으로
    세지 않는다).
  - **`evals/opeval/moe.py`** — 목표 달성·전력 보존·보급/통신 가동률·근거 충실도를 **벡터로** 낸다.
    `moe.toml`(시나리오별 심판, 학습 금지)이 세 문턱(600/600/700)을 정하고, 통신 가동률만 틱 훅에서
    표본한다(코어에 누적기가 없다 — 코어 0줄).
  - **`evals/opeval/season.py`** — `[[entrant]]` × `[[anchor]]` × 짝 시드 × 진영 스왑 × rung 사다리
    (`5→15→20`). 진화 시드(`7-26`)와 held-out(`27-46`)을 분리하고, 예산이 바닥나면 `truncated`다.
  - **`evals/opeval/gate.py`** — G-1 구조 · G-2 앵커 대비 −3%p 이내 · G-3 유효율 0.95 · G-4 비용 +20% ·
    G-5 held-out · G-6 표본 · G-7 노이즈(CI 겹치면 싼 쪽) · G-8 상한 초과 0 · G-9 카탈로그 동일 ·
    G-10 개입 +10%p(플래그) · G-11 근거 0.95/0건 · G-12 폴백 비율 <50% · G-13 앵커 동결(시즌 핀 == 교전 앵커 해시).
    G-12에서 폴백이 50% 이상이면 실패(후보 결정 0이면 해당 없음), 폴백 비율은 통과했지만 모델 호출이
    0이면 **사람 검토 플래그**(`review`, 탈락 아님)를 남긴다. 명령 유효율(G-3)·상한 초과(G-8)·폴백 비율(G-12)은
    **rung 하나로 조기 탈락**한다. (P4-8 착수 당시 G-1~G-11이었고 G-12는 #19/PR #43, G-13은 #30/PR #48에서 추가됐다.)
  - **`evals/opeval/archive.py`** — 6x6 로그 빈 아카이브, `pointer.json` 교체, `releases.md` 한 줄,
    `rollback`은 **포인터만**(교전·비용은 되돌리지 않는다, I-9).
  - **검증(T0)** — fixture 시즌을 두 번 돌려 `gate.json`·`moe.json`·`table.json`이 **바이트 동일**,
    G-1~G-13 경계 단위 테스트(3.0%p·0.95·+20%·CI 겹침·근거 0.95·폴백 50%·앵커 동결), 승격 거부·롤백, 번들 제안 적용/거부
    (`tests/unit/test_opeval_{bundle,moe,gate,season}.py`·`tests/integration/test_opeval_cli.py`).

- **P4-9 오퍼레이터 콘솔** — 지휘통제 화면을 세운다. 사람이 보는 것은 점수가 아니라 **승인할 근거와
  리스크**이고, 개입의 단위는 부대가 아니라 **COA**다(설계 §4.8, SD-9·SD-10).
  - **서버 계약은 추가만** — `state` 메시지에 `coa`·`approval`·`moe` 블록이 붙고, `GET
    /matches/{id}/decisions`(라우팅+신용 조인)가 늘었다. 콘솔 블록을 주지 않으면 기존 메시지 그대로다.
  - **`fog` 뷰 격리(I-6)** — 요청 진영의 COA·보류 항·MOE·시계열만 **만들어 넣는다**. 상대 진영 키,
    전역 승인 카운터·다이제스트, 상대 시계열은 가린 값이 아니라 **없는 값**이다. 진영별 수치는
    `ApprovalQueue.side_summary()`(읽기 전용)가 센다.
  - **MOE는 시계열로** — `evals/opeval/moe.py`의 순수 산식을 라이브에서 그대로 부르고, 통신 가동률만
    러너의 틱 훅에서 표본한다(코어 0줄). 미측정은 `None`이지 0이 아니다 — 표본이 없으면 준비도·임무
    성공이 `None`으로 남는다.
  - **승인 기본값은 여전히 꺼짐** — `[approval] enabled`의 기본값을 뒤집으면 룰봇 기준선·`golden/*`·
    레거시 3좌석 해시가 바뀐다(SPEC §12.10). 콘솔은 **매치별로** A-2를 켠다(`POST /matches`의
    `approval`). 운영 기본값 전환은 기준선 재측정과 함께 별도 PR이다.
  - **검증(T0)** — `fog` 격리, 승인 큐 상호작용 E2E(매치 기동 → 보류 → 승인/기각/수정 → WS 상태 반영 →
    `operator.jsonl` 감사 행 → `verify_approval` OK), MOE 시계열 상한·결정론, 리플레이 무손상
    (`tests/unit/test_console_blocks.py`·`tests/integration/test_operator_console.py`·`web/tests/console.test.ts`).

- **P4-10 실 모델 `[T2]` 시즌 1회전 + 세대 1회 진화** — 룰봇 fixture로만 돌던 자가성장 루프를
  **실제 모델 응답**으로 처음 끝까지 돌렸다(`opeval/seasons/s-2026-12-a/season.real.toml`).
  - **돌린 것** — 시즌 1회전(g000) → 리플렉터 진단 → 후보 `g001-cand-2` → 게이트(당시 실행 기준 G-1~G-11; 현재는 G-1~G-13).
    조건: `sc-east-coast-01` 600틱(60초)·cadence 50·프롬프트 상한 2,200·진화 시드 7·held-out 27·스왑,
    `[gate] rungs = [1]` → **n = 1, 4교전**, 상한 `CG_MAX_USD=3.00`.
  - **지출** — **43,896 µUSD ($0.0439)**, 교전당 10,974 µUSD, 호출당 914 µUSD. 단가표는 피크 상한
    (µUSD/1k: 입력 300·캐시 히트 6·출력 1,200)이라 실지출은 그 이하다. 교전 한 판 12회 호출·
    캐시 히트 34.1%·평균 지연 1,321 ms·p95 1,541 ms·프롬프트 추정 1,644~2,111(초과 0).
  - **결과** — 임무 성공 0.25(1/4, Wilson 0.046~0.699) vs 앵커 0.50(2/4), 유효율 0.890(최저 0.8433),
    근거 충실도 **0‰**(모델이 COA 근거를 내지 않는다). 리플렉터는 분류 2종·제안 3건(플레이북 2문장 +
    `prior_p95_ms.fast = 1,797`)을 냈고, 게이트는 **G-6(표본)만 실패 → 승격 불가**로 막았다.
  - **설계로 돌려볼 것 넷과 현재 상태** — ① 추론을 기본으로 켠 모델은 2,000 ms 데드라인을 100% 넘는다(12/12
    `TIMEOUT`) → `CG_LLM_EXTRA_BODY`로 추론을 끈 조건이 이 수치의 전제다. ② 측정 p95를 그대로 사전으로
    쓰는 재보정은 양 티어를 다 탈락시켜 `no_tier_fits` 24/24로 라우터를 굶긴다 → **R-2 상한으로 해결**(#20, PR #47).
    ③ **게이트 맹점** — 호출 0·폴백만 있는 후보가 G-2·G-3·G-4를 통과했다(표본 G-6 하나만 막음) →
    **G-12 추가로 해결**(#19, PR #43, 현재 게이트 13개). ④ 게이트 재실행이 g000 교전 아티팩트를 덮는 문제(`match_id`에 세대 없음) →
    **`match_id`에 세대 포함으로 해결**(#21, PR #45).
  - **한계는 숨기지 않는다** — 이 환경은 한 프로세스가 5분을 넘지 못해 사다리를 `n = 1`까지만 올렸고,
    C-7~C-13의 대조군(`fixed:deep`·`legacy3`·상한 off·`coa` on/off)은 돌리지 않았다. 그래서 이 실행은
    설계 §0.2의 주장을 **증명하지 않는다** — 루프가 실 모델로 돈다는 것과, 그 자리에서 드러난 네 가지
    사실만 남긴다(SPEC §12.12).

```bash
uv sync
uv run pytest                        # Python (unit + determinism + integration)
uv run ruff check . && uv run ruff format --check .
uv run mypy --strict src
uv run lint-imports                  # 계층 경계 계약 7개 (라우터·리플렉터의 결정론 포함)
uv run python scripts/verify_spec.py # SPEC 계약 코드 == src, 런타임 계층 등재 확인

make web                             # 웹: npm ci → tsc --noEmit → vitest → vite build

# 헤드리스 매치 1판 → runs/{match_id}/
cat > match.toml <<'TOML'
[match]
scenario = "sc-east-coast-01"
seed = 7
record = true
speed = 0
seat_mode = "c2"          # 기본: 진영당 TOC-C2 1좌석. "legacy" = 3좌석 대조군

[side.blue]
commander = { adapter = "rulebot" }

[side.red]
commander = { adapter = "rulebot" }

[routing]                  # 2티어 모멘트 라우팅 (기본 켜짐)
policy = "deadline_first"  # 또는 "fixed" + fixed_tier = "fast"|"deep" (대조군)
prior_p95_ms = { fast = 300, deep = 900 }   # 생략 시 데드라인 60%/95%

[approval]                 # COA 승인 게이트 (기본 꺼짐, P4-6)
enabled = true             # 켜면 A-2 — 고영향만 사전 승인
policy = "A-2"             # A-0(모두 승인) / A-1(자동+사후) / A-2(고영향만)
timeout_ticks = 60         # 보류 항 만료 = 6초
restricted_zones = [[9, 7]]  # ROE 제한 구역 — 이 안을 겨누는 화력은 사전 승인
TOML
uv run cg match run --config match.toml
uv run cg replay verify runs/m-s7-east-coast-01
uv run cg replay routing runs/m-s7-east-coast-01   # 라우팅·명령·신용 조인
uv run cg replay credit  runs/m-s7-east-coast-01   # 신용 재계산 == 저장 바이트
uv run cg replay approval runs/m-s7-east-coast-01  # 승인 감사: 보류 1 : 종결 1

# 오퍼레이터 콘솔: 브라우저에서 http://127.0.0.1:8080/ — 새 매치 dialog에서 "오퍼레이터 승인(A-2)"을 켠다
uv run cg match serve --config match.toml
curl -s localhost:8080/healthz
curl -s -X POST localhost:8080/matches -H 'content-type: application/json' \
  -d '{"seed": 7, "pacing_ms": 100, "speed": 1, "approval": {"enabled": true, "policy": "A-2"}}'

# 콘솔 블록(②③⑥)은 state 메시지에, ⑤는 REST로 — `fog`는 요청 진영만 준다(I-6)
curl -s 'localhost:8080/matches/m-s7-east-coast-01/state?view=fog&side=BLUE' | jq '.approval.queue'
curl -s 'localhost:8080/matches/m-s7-east-coast-01/decisions?side=BLUE&limit=10'   # ⑤ 결정 감사 추적
curl -s -X POST localhost:8080/matches/m-s7-east-coast-01/approval \
  -d '{"side":"BLUE","coa_id":"coa-000250-06","action":"reject","reject_reason":"bad_intel"}' \
  -H 'content-type: application/json'

# 리플레이: 브라우저에서 http://127.0.0.1:8081/
uv run cg replay serve runs/m-s7-east-coast-01 --port 8081

uv run python scripts/run_balance_gate.py 20 27000   # P1-8 밸런스 게이트

# 작전 평가(OPEVAL) — 시즌 → 평가표 → 진단 → 게이트 → 승격/롤백 (P4-8)
uv run cg opeval run      --season opeval/seasons/fixture-s/season.toml   # table.json/md·moe.json
uv run cg opeval table    --season fixture-s                             # table.md 재생성
uv run cg opeval diagnose --season fixture-s --bundle blue-anvil --apply 1  # 제안 → 후보 세대
uv run cg opeval credit   runs/opeval/m-fixture-s-e07br10                # 신용 재계산 == 저장본
uv run cg opeval gate     --season fixture-s --bundle blue-anvil --candidate g001-cand-1
uv run cg opeval promote  --bundle blue-anvil --candidate g001-cand-1    # 게이트 통과 시에만
uv run cg opeval rollback --bundle blue-anvil --to g000                  # 포인터만 되돌린다

# 실 모델 [T2] — 플래그·상한·단가표가 없으면 시작하지 않는다 (P4-10, SPEC §12.12)
set -a && . ./.env && set +a
export CG_ALLOW_REAL=1 CG_MAX_USD=3.00
export CG_LLM_MODEL=<모델> CG_BLUE_FAST_LLM_MODEL=<모델> CG_BLUE_DEEP_LLM_MODEL=<모델>
export CG_LLM_EXTRA_BODY='{"<추론 필드>": {"type": "disabled"}}'   # 2,000 ms 데드라인용
uv run cg opeval run    --season opeval/seasons/s-2026-12-a/season.real.toml
uv run cg opeval diagnose --season opeval/seasons/s-2026-12-a/season.real.toml --bundle blue-anvil --apply 1
uv run cg opeval gate   --season opeval/seasons/s-2026-12-a/season.real.toml \
  --bundle blue-anvil --candidate g001-cand-2 --baseline-cost-micro 10974

make check                           # lint + typecheck + test
```

### LLM 지휘관 꽂기 (Phase 2)

모델은 코드가 아니라 설정이 고른다. **선택자는 `rulebot` 또는 `llm[:MODEL][@BASE_URL]` 하나**이고,
엔드포인트·키·모델은 `.env`에서 온다(`.env.example`은 이름만). 코드에는 제공자 이름이 없다(D-4).

```bash
# 엔드포인트·모델·키는 환경변수로 (공통 또는 진영별)
#   CG_LLM_BASE_URL / CG_LLM_API_KEY / CG_LLM_MODEL
#   CG_BLUE_LLM_* / CG_RED_LLM_* (있으면 공통보다 우선)

# 1) 선택자 하나로 진영의 사령관·부대장을 바꾼다
uv run cg match run --config match.toml --blue-agent llm:MODEL --red-agent rulebot \
  --speed 1 --pacing-ms 20 --ticks 3000

# 2) 모델 이름은 환경변수가 고른다 (CG_LLM_MODEL)
uv run cg match run --config match.toml --blue-agent llm --red-agent rulebot

# 3) 엔드포인트까지 직접 준다 (로컬 서버는 키 없이도 된다)
uv run cg match run --config match.toml --blue-agent llm:MODEL@http://127.0.0.1:8000/v1 \
  --speed 1 --pacing-ms 20 --ticks 3000

# 4) 역할을 따로: 사령관만 LLM, 부대장은 룰봇
uv run cg match run --config match.toml --blue-commander-agent llm:MODEL
```

`match.toml`에 직접 적어도 같다(`base_url_env`는 **이름**만).

```toml
[side.blue]
commander = { adapter = "llm", model = "MODEL-A", base_url_env = "CG_LLM_BASE_URL" }
battalion = { adapter = "llm", model = "MODEL-B", base_url_env = "CG_LLM_BASE_URL" }  # c2 모드에서는 쓰지 않는다
```

- **좌석 모드**: 기본은 진영당 `TOC-C2` 한 좌석이라 `commander` 설정이 그 좌석에 꽂힌다(설계 §4.1).
  옛 3좌석(사령관·부대장·소티)으로 돌리려면 `--seat-mode legacy`(또는 `[match] seat_mode = "legacy"`)를
  준다 — 통합이 성과를 깎았는지 같은 코드로 비교할 때만 쓴다.

- **`--speed 0`(가속)은 LLM과 함께 쓸 수 없다.** 판단 데드라인은 틱 단위라 가속 모드에서는 벽시계에서
  사라지고, 모든 관측이 조용히 타임아웃된다. 실행기가 이를 거부하고 `--speed 1 --pacing-ms 20`을 안내한다.
- 웹/API도 같은 선택자를 쓴다: `POST /matches` 본문에 `"blue_agent": "llm:MODEL"`, 환경변수가
  채워졌는지는 `GET /config`의 `agents.ready`(진영별 true/false)와 `agents.env_names`(이름만)로 확인한다.

### Evals: 모델·룰봇을 같은 조건에서 비교하기 (Phase 3)

```bash
# T0 스위트 — 룰봇 + 스크립트 인간. LLM 호출 0회, 결정론적. 리포트를 evals/에 쓴다.
make evals-t0
#   = uv run cg eval run --matrix evals/smoke.toml --out evals --runs-dir runs/evals/t0

# 한 매치업만, 진영을 바꿔 가며 비교 (엔드포인트·키·모델은 환경변수: CG_LLM_BASE_URL 등)
uv run cg eval compare --a llm:MODEL --b rulebot --seeds 7-10 --ticks 3000 \
  --allow-real --max-usd 0.05 --out runs/evals/compare

# `[T2]` 게이트 — 실측은 플래그와 상한 없이는 **코드가 거부**한다(AGENTS §6.5)
set -a && . ./.env && set +a
CG_ALLOW_REAL=1 CG_MAX_USD=0.08 uv run cg eval run --matrix evals/t2-gate.toml \
  --out runs/evals/t2 --runs-dir runs/evals/t2/runs
```

- 결과: `report.json`(기계) + `report.md`(사람, §8.4 5절 구조 + 표준 비교표). 승률에는 항상
  **n·시드 범위·진영 스왑**이 붙고, Wilson 95% CI를 함께 쓴다.
- 측정하지 않은 지표는 0이 아니라 `-`다. 지금은 `comms_resilience`(이벤트에 부대 ID가 없다)와
  `friendly_fire_rate`(엔진에 오사 모델이 없다) 둘이다 — 모델 부재를 0%로 팔지 않는다.
- 진영 스왑은 실제 좌석 배치다. 같은 에이전트끼리 붙는 자기 대전은 비교표에서 빼고 **좌석 승률**로
  읽는다(좌석 편향 기준선).
- 인간 개입은 스크립트 대역(`human = "scripted"`)으로 A/B를 돌린다. 실사람이 아니라는 사실은
  리포트에 그대로 적힌다.

**한계**: 룰봇 매치는 아직 4천~5천 틱에 전멸로 끝난다(45분 완주는 밸런스 후속 작업).
LLM 어댑터의 구조 검증은 로컬 스텁 모델과의 **연동(T0)**이고, 실 모델 수치는 `[T2]` 게이트
(`CG_ALLOW_REAL=1` + `CG_MAX_USD`)를 통과한 `cg eval run`에서만 나온다. 80틱·2시드 게이트
한 번으로는 승률을 주장하지 않는다(좌석 편향이 더 크다). 이 저장소의 수치는 성능 주장이 아니라
조건이 붙은 **증거**다 — AGENTS §6, SPEC §8.5.
