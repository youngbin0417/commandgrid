# AGENTS.md — CommandGrid 코딩 에이전트 지침

| 항목 | 값 |
|---|---|
| 대상 | 이 저장소에서 코드를 작성·수정하는 모든 AI 코딩 에이전트(사람 리뷰어 포함) |
| 짝 문서 | [`SPEC.md`](./SPEC.md) — 제품·프로토콜 계약 |
| 우선순위 | 충돌하면 **SPEC.md가 이긴다.** 단 §6(검증 원칙)만은 이 문서가 상위다 |
| 최종 갱신 | 2026-12-29 (#38 반영 — 암묵 계약 문서 `docs/design/implicit-contracts.md` 확정, §2 승격 증거의 시즌 바인딩 `season_spec_hash`·`season_result_hash` 구현. 앞선 #24: Phase 4 종료 시점 문서·프로세스 드리프트 정리) |
| 현재 단계 | Phase 1 완료(1-A 코어·P1-8 밸런스 n=20 통과 → 1-B-1 `harness/`·`server/`·`cli.py` → 1-B-2 `web/` TS+Canvas 2D·리플레이) → **Phase 2 T0 구조 완료**(`agents/llm.py` OpenAI 호환 어댑터·cadence·예산 계상 — SPEC §10상 P2-4·P2-5·P2-7 `[T2]` 미측정, P2-6 미구현) → **Phase 3 T0 구조 완료**(`evals/` 스위트·`cg eval`·`[T2]` 게이트 — P3-2 실측 n≥20 미실행(n=4 게이트까지), P3-3 `comms_resilience`·`friendly_fire_rate` 미측정) → **PR #6 완료**(온톨로지 카탈로그 `data/ontology.json`·능력 기반 판정·`sc-ridge-defense-01`) → **PR #8 = P4-0 완료**(`core/bake.py`·해시 계약 v2·micro-USD·좌석 오버라이드) → **P4-1 완료**(조회 카운터 0·`world.ontology` 접근 경계) → **P4-2 완료**(단일 `TOC-C2` 좌석·좌석 스펙 11종/12개/20틱·`fallback.py`·레거시 3좌석 대조군) → **P4-3 완료**(프롬프트 하드 상한 2,200·L0~L4 사다리·`SKIPPED`/`prompt_over_cap`) → **P4-4 완료**(순수 모멘트 라우터·`routing.jsonl`) → **P4-5 완료**(결정 단위 신용 `credit.{SIDE}.jsonl`) → **P4-6 완료**(COA 봉투·승인 큐 A-0/A-1/A-2·`coa.{SIDE}.jsonl`·`operator.jsonl`) → **P4-7 완료**(리플렉터 — 진영별 투영 화이트리스트·실패 분류 17종·제안 17종·`None` 상한 강제) → **P4-8 완료(당시 G-1~G-11)**(작전 평가·승격 게이트 — 번들 세대·`bundle_hash`·MOE 벡터·고정 앵커 짝 비교·rung `5→15→20`·`pointer.json`·롤백·`cg opeval`) → **P4-9 완료 `[T0]`**(오퍼레이터 콘솔 — `console_api`·`moe_api`·`state` 블록 additive·`/decisions`·웹 콘솔 6패널·`fog` 격리, `[approval] enabled` 기본 꺼짐 유지 #22) → **P4-10 실측 1회전 실행 `[T2]`**(실 모델 `s-2026-12-a` — 600틱·`n=1`·4교전·지출 43,896 µUSD, **계약 사다리 `5→15→20` 미달·승격 0회·C-7~C-13 미증명 #23**) → **후속 정합 완료(현재 게이트 G-1~G-13 13개)**(G-12 fallback 비율 #19·R-2 상한 #20·`match_id` 세대 구분 #21·`pointer` `bundle_hash` 대조 #34·G-13 앵커 동결 #30 A). **미해결 이슈**: #22(A-2 기본 꺼짐)·#23(계약 사다리 실측)·#29(R-3·R-6 적용 조건)·#30 B(앵커 승계)·#46(실측 아티팩트 보존) |

---

## 0. 이 문서의 지위

CommandGrid는 **"모델이 없어도 돌아간다"** 는 주장 위에 서 있다. 그 주장은 코드 구조가 지켜 줄 때만 참이다. 그래서 규칙은 "권장"이 아니라 **기계적으로 검사 가능한 형태**로 적는다. 검사할 수 없는 규칙은 여기 쓰지 않는다(그건 취향이다).

---

## 1. 프로젝트 한눈에

100 ms 결정론적 틱으로 육군 작전 단위 전투를 돌리는 실시간 C2 워게임. 지휘관·부대장 자리에 룰봇·인간·LLM을 꽂을 수 있다. LLM은 **선택적 상위 지휘관**이고, 엔진은 LLM을 모른다.

너가 만드는 것은 6개 계층이다:

```text
core/      순수 엔진 (ids terrain units comms supply air orders intent snapshot world tick ontology bake)
scenarios/ 시나리오 데이터 (엔진 기능 추가 없이 새 전장) + data/ontology.json 로더
agents/    어댑터 (rulebot, llm, human bridge, replay)
harness/   실시간 루프·스케줄·예산·아티팩트
server/    FastAPI + WebSocket + 정적 웹
web/       캔버스 UI (그리기만)
```

상태 확인:

```bash
make check      # ruff + mypy + unit + determinism (커밋 전)
make bench      # 틱 p95, 매치 wall-clock
make evals      # P1-8 밸런스 게이트 (룰봇 n=20 → evals/balance.json)
make evals-t0   # Phase 3 Evals T0 스위트 (룰봇 + 스크립트 인간) → evals/report.*
make evals-t2   # Phase 3 [T2] 실측 게이트 (CG_ALLOW_REAL=1 + CG_MAX_USD 필요)
```

### 1.1 확정된 결정 (2026-12-15)

| # | 결정 | 저장소에서의 의미 |
|---|---|---|
| **D-1** | **모델 완전 비의존.** 엔진·틱·명령 프로토콜은 LLM을 모른다. 어댑터는 `observe(FogOfWarSnapshot) -> list[Order]` 하나 | `core/`는 `agents/`를 import하지 않는다. LLM 호출 0회로 매치가 완주한다(CI) |
| **D-2** | **육군 작전 단위 전투가 주축.** 공군은 상시 소티 레이어, 해병·함포는 상륙 이벤트에서만 | 함대전·물리 공중전·대전략 코드는 만들지 않는다 |
| **D-3** | **결정론 = 제품 기능.** 정수 시뮬레이션, 카운터 RNG, 정렬 순회, 상태 해시 | 리플레이 해시가 다르면 기능 회귀다 |
| **D-4** | **BYO-LLM은 설정 변경.** OpenAI 호환 `base_url`/`model`만 바꾼다 | 새 모델 추가에 코드 변경 금지 |
| **D-5** | **실시간은 기다리지 않는다.** 늦은 판단은 폐기, 부대는 마지막 태스크 지속 | 엔진은 절대 블로킹 대기하지 않는다 |
| **D-6** | **웹 UI는 TypeScript + Canvas 2D.** 프레임워크 없음 | `web/`은 정적 TS. 규칙 계산 금지(N-18) |
| **D-7** | **모델 예산 기본 무제한(None) + 소비 추적.** 상한은 설정으로만 켠다 | `AgentQuota` 기본 None, `BudgetUsage`는 항상 기록 |
| **D-8** | **프롬프트는 영어 시스템 프롬프트 + 한국어 지명·시나리오명** | §부록 C 템플릿 유지 |
| **D-9** | **코어는 Python으로 쭉 진행.** 경계(core/agents/harness)를 유지해 추후 코어만 최적화 가능하게 | N-4 경계 계약을 계속 지킨다 |

이 다섯 줄을 바꾸는 일은 곧 계약 변경이다: `SPEC.md` §1.3·§3.5와 이 표를 함께 고치고 PR 본문에 이유를 쓴다.

### 1.2 로드맵 (요약 — 상세 AC는 SPEC §10)

| Phase | 목표 | 끝났다고 말할 수 있는 조건 |
|---|---|---|
| **1. 엔진 + 룰봇 + 웹 캔버스** | LLM 없이 45분 경기가 완주되고 브라우저에서 관전·개입 | 27,000틱 완주, 같은 시드 동일 해시, 틱 p95 ≤ 8 ms @60부대, 인간 개입 H-1~H-6, 리플레이 해시 일치, **밸런스 게이트(승률 20~80%)** |
| **2. 모델 비의존 어댑터 + 계층형 AI + Human Override** | LLM 지휘관을 꽂으면 이기고 질 수 있고, 통신이 끊겨도 무너지지 않는다 | 룰봇+LLM 매치 완주, `order_validity ≥ 0.95`, cadence·예산 준수, fallback 준수율 ≥ 0.90, `override_alignment ≥ 0.6`, 설정만으로 모델 교체 — **어댑터·선택자·계상은 완료(T0)**, 위 수치는 실측(T2) 대기 |
| **3. 리플레이 + BYO-LLM 대전 + Evals** | 서로 다른 모델을 같은 조건에서 붙여 승률·효율을 숫자로 말한다 | 진영 스왑 n≥20, §8.2 지표 전부 + CI, 비교 리포트, 명령 로그 리플레이 일치 100% |

**Phase를 건너뛰지 않는다.** Phase 1의 결정성·밸런스 게이트가 없으면 Phase 2의 승률은 측정 오차인지 실력인지 구분할 수 없다.

### 1.3 디렉토리 구조

```text
projects/commandgrid/
├── SPEC.md                 ← 이 계약
├── AGENTS.md               ← 이 문서
├── README.md
├── pyproject.toml · uv.lock · Makefile
├── BALANCE.md               ← 계수 변경 기록 (N-17)
├── golden/hashes.json       ← 결정론 기준선 (sc-east-coast-01)
├── golden/ridge-defense.json ← 결정론 기준선 (sc-ridge-defense-01)
├── .importlinter → pyproject [tool.importlinter] · .gitignore
├── design/
│   ├── VERIFICATION.md     ← Phase 0 검증 기록
│   └── contract/           ← SPEC 코드의 실행 사본 (Phase 1에서 src로 승격)
├── scripts/
│   ├── verify_spec.py      ← SPEC 코드 블록 추출·검증
│   ├── bench_tick.py
│   └── check_determinism.py
├── src/commandgrid/
│   ├── data/                ← ontology.json (병종·무기·능력·상성 카탈로그, 패키지 포함 데이터)
│   ├── core/               ← ids terrain units comms supply air orders intent
│   │                         snapshot agents world tick ontology bake
│   ├── scenarios/          ← ontology.py(카탈로그 로더) east_coast.py ridge_defense.py (데이터)
│   ├── agents/             ← rulebot.py, llm.py, human.py, replay.py, registry.py
│   │                         league/router.py (순수 모멘트 라우터, N-22)
│   │                         league/coa.py (COA 봉투·근거 참조 무결성, N-28)
│   ├── harness/            ← clock.py scheduler.py router.py budget.py artifacts.py
│   │                         runner.py replay.py tier.py routing.py verify.py approval.py
│   ├── server/             ← app.py, ws.py, human_api.py, replay_api.py,
│   │                         map_api.py, static.py, replay_app.py, console_api.py, moe_api.py
│   ├── evals/              ← matrix.py runner.py metrics.py gate.py pilot.py report.py
│   │                         opeval/reflector.py (진영별 투영 → 실패 분류 → 상한 강제 제안, P4-7)
│   │                         opeval/bundle.py (번들·세대·지문·제안 적용) moe.py (MOE 벡터·임무 성공)
│   │                         opeval/season.py (앵커·짝 시드·rung) table.py (평가표·moe.json)
│   │                         opeval/gate.py (G-1~G-13·gate.json) archive.py (승격·롤백)
│   │                         opeval/evolver.py (진단→제안→후보) projection.py (진영 투영, I-6)
│   └── cli.py              ← `cg` 엔트리포인트 (match new/run/serve, replay, report, eval, opeval)
├── web/                    ← TypeScript + Canvas 2D (Vite 빌드 → web/dist)
│   ├── index.html · package.json · tsconfig.json · vite.config.ts
│   ├── src/                ← main protocol store render hud commands api geometry style
│   └── tests/              ← vitest (store·commands·geometry·render 스모크)
├── tests/
│   ├── unit/               ← core 규칙·검증
│   ├── determinism/        ← 해시 회귀
│   ├── integration/        ← 룰봇 매치 완주, 하네스 실행, FastAPI/WS 서버
│   ├── e2e/                ← 웹 개입·리플레이
│   └── real/               ← pytest -m real (LLM, 비용)
├── bench/                  ← tick_bench.json, match_bench.json
├── evals/                  ← 스위트 TOML(smoke·t2-gate)·balance.json·report.json/md
├── opeval/                 ← 번들 세대(agents/)·시나리오 심판(scenarios/*/moe.toml)·시즌(seasons/)
└── runs/                   ← gitignore. 매치 아티팩트
```

**규칙**

- `src/` 레이아웃 고정. `uv run`으로 실행.
- `runs/`, `bench/` 결과물, `.verify/`는 커밋하지 않는다(기준선 JSON만 예외).
- `web/`은 TypeScript + Canvas 2D이고 Vite로 `web/dist`를 만든다. 서버는 그 산출물만 서빙하며,
  `node_modules/`·`dist/`는 커밋하지 않는다. 프레임워크는 쓰지 않는다(D-6).

---

## 2. 절대 규칙 (Non-negotiables)

위반하면 리뷰 반려가 아니라 **CI가 막는다**.

| # | 규칙 | 강제 수단 |
|---|---|---|
| N-1 | Python **3.12+**, 의존성은 **`uv`만** | `uv.lock`, CI `uv sync --frozen` |
| N-2 | `ruff check` 오류 0, `ruff format --check` 변경 0 | `make lint` |
| N-3 | `mypy --strict` 오류 0 (`src/` 전체) | `make typecheck` |
| N-4 | `core/`는 **stdlib + pydantic만** import. `agents/`, `harness/`, `server/`, `web`, `openai` import 금지 | `import-linter` 계약 + `tests/unit/test_core_purity.py` |
| N-5 | `core/`에 **네트워크·파일 I/O·벽시계·환경변수·전역 `random`** 금지 | N-4 계약 + 코드 리뷰 |
| N-6 | 시뮬레이션 수치는 **정수**(1/1000 고정소수점). `float` 금지 | 리뷰 + `test_no_floats_in_state` |
| N-7 | 난수는 `counter_uniform(seed, tick, purpose, a, b)`만. 호출 순서 의존 금지 | `grep -r "random\." src/commandgrid/core` CI |
| N-8 | 모든 순회는 `sorted(...)`. dict/set 삽입 순서 의존 금지 | 리뷰 + 해시 회귀 테스트 |
| N-9 | **같은 시드 → 같은 `state_hash`**. 실패하면 기능 회귀 | `pytest -m determinism` |
| N-10 | **LLM 없는 매치 완주 테스트가 항상 CI에 있다** | `tests/integration/test_rulebot_match.py` |
| N-11 | 어댑터는 `FogOfWarSnapshot`만 받는다. `WorldState` 직접 접근 금지 | 타입 시그니처 + 하네스 |
| N-12 | 적이 쓴 텍스트(이름·rationale·의도)를 프롬프트에 넣지 않는다 | `build_snapshot` 단위 테스트 |
| N-13 | 시크릿·API 키·엔드포인트 경로를 코드·로그·커밋에 넣지 않는다. 호스트만 | `pre-commit` 시크릿 스캔 |
| N-14 | 테스트는 결정적이다. 시드 없는 난수, 벽시계, 네트워크 금지 | `pytest` 설정 + 리뷰 |
| N-15 | **모의 성공은 통과가 아니다.** LLM 스텁·룰봇 결과를 "성능"으로 쓰지 않는다 | §6.3 |
| N-16 | 새 Order 종류·병과·국면은 **계약(스키마+검증+테스트) 먼저** | PR 템플릿 체크박스 |
| N-17 | 밸런스 계수(`BAND_EFFECTS`, `BalanceProfile`, **온톨로지 카탈로그의 사거리·전투력·기동**) 변경은 **별도 PR** + 리플레이 영향 기록 | 리뷰 + `BALANCE.md` |
| N-18 | 웹은 상태를 **그리기만** 한다. 규칙·보간 외 계산 금지 | 리뷰 |
| N-19 | 엔진은 LLM 응답을 기다리며 **블로킹하지 않는다** | `ASYNC` 린트 + 타임아웃 테스트 |
| N-20 | PR 하나 = 관심사 하나. 변경 ≤ 400줄(테스트·데이터 제외) | PR 템플릿 |
| N-21 | **번들은 데이터다.** 지휘 에이전트 세대는 코드 생성이 아니라 데이터(플레이북·기억·티어 모델 ID)다 | `bundle.toml` 스키마 검증 (P4-6) |
| N-22 | **라우터는 순수 함수다.** `RouterContext` → `TierPlan`, 클록·난수·네트워크·환경변수 없음 | **순수성 강제** — `pyproject.toml` import 계약(`agents.league.router` → `time`·`random`·`os`·`secrets`·`asyncio`·`socket`·`httpx`·`openai`·`harness`·`server` 금지) + `tests/unit/test_harness_moment_router.py`(AST 금지 import·재현성) |
| N-23 | **학습은 계약을 건드리지 않는다.** 코어·시나리오·카탈로그·밸런스·평가 시드·단가·신용·MOE 가중치·프롬프트 상한은 학습 대상이 아니다 | 제안 스키마 검증 (P4-7) |
| N-24 | **세대 채택에는 게이트 증거가 필요하다.** 고정 앵커 + paired 비교 + held-out 시드 + 사람 승인. 증거는 후보·`bundle_hash`·시즌 해시(`season_spec_hash`·`season_result_hash`)에 묶이며 재실행·스펙 변경 시 무효(#38) | `gate.json` (P4-8, 시즌 바인딩 #38) |
| **N-25** | **핫패스는 카탈로그를 조회하지 않는다.** `step()`·`validate_order()`·관측 판정은 `BakedOntology`만 읽는다 | **bake 가드 테스트** — `OntologyCatalog` 조회 메서드를 전부 예외로 만든 채 1,000틱 완주 + **조회 카운터 0** 계측 (`tests/determinism/test_bake_guard.py`) · **원문 접근 경계 테스트** (`tests/unit/test_ontology_access_boundaries.py`) |
| **N-26** | **프롬프트는 상한을 넘겨 나가지 않는다.** 넘으면 자르고, 못 자르면 호출하지 않는다(`SKIPPED`) | **조립 하드 검사** — 실제 전선 바이트를 재는 `tests/integration/test_prompt_budget_match.py` + 두 시나리오·여러 틱 `tests/unit/test_prompt_sections.py` + `metrics.prompt_budget.skipped`/`over_cap` |
| **N-27** | **좌석은 진영당 1개다**(단일 C2). 레거시 `BATTALION`·`SORTIE`는 옵트인 대조군 | `harness/seat.py` + `manifest.agents[].seat_id` + `metrics.seats` — `tests/unit/test_harness_seat.py` · `tests/integration/test_single_seat_match.py`(진영당 1좌석·호출 수 540/120) · `tests/integration/test_legacy_seats.py`(대조군 해시 불변) |
| N-28 | **COA의 근거는 참조다.** COP·온톨로지에 실재하는 ID만 쓰고, 없는 참조는 버리고 센다 | `coa.validate(cop, baked)` (P4-6) |
| N-29 | **고영향 작전은 승인 없이 실행하지 않는다.** ROE가 사전 승인으로 정한 항은 승인 전까지 엔진에 닿지 않는다 | `approval` 게이트 + 감사 로그 (P4-6) |

> N-21~N-24·N-28·N-29는 Phase 4 계약으로 **지금 문서에 못박았고**, 기계적 강제는 표기한 단계에서 켠다.
> P4-4까지 강제하는 것은 **N-22**(순수 라우터 — import 계약 + AST 테스트 + 같은 시드 결정 다이제스트
> 동일), **N-25**(bake 가드 + 조회 카운터 0 + 원문 접근 경계), **N-26**(상한 2,200 — 실제 전선 바이트
> 측정 + L4 `SKIPPED` 계상), **N-27**(좌석 1개 + `seat_id` 기록 + 로컬 테스트)와 N-20의 변경 크기
> 규율이다. 계약 문서 일부는 "레거시 전용"으로
> 이름을 바꿔 남겼다 — 레거시 대조군이 P4-2 이전과 같은 코드를 지나야 비교가 성립한다(§4.7).
>
> **P4-6이 켜는 것**: **N-28**(COA 근거 참조 무결성 — `coa.validate`, 없는 참조만 버리고
> `dropped_rationale`에 계상)과 **N-29**(고영향 작전 승인 — `harness/approval.py`의 트리거·큐·감사).
> 단 승인 **게이트**는 매치·번들 설정 `[approval] enabled`로 켜며 **기본값은 꺼짐**이다: 켜면 고영향
> 항(소티·재밍·제한 구역 화력)이 오프레이터 없는 해드리스 판에서 만료되어 룰봇 기준선·레거시 3좌석
> 대조군의 수락 수·해시가 바뀐다(SPEC §12.10 표). COA 봉투·근거 검증·`coa.{SIDE}.jsonl` 기록은
> 설정과 무관하게 항상 켜진다. 콘솔(P4-9)의 운영 기본값을 A-2로 뒤집는 일은 기준선 재측정과 함께
> 별도 PR이다(추적 이슈 #22).
>
> **P4-7이 켜는 것**: **N-23**의 리플렉터 몫 — 진단(`diagnose`)과 제안(`propose`)이
> `core/`·`scenarios/`·`data/ontology.json`·밸런스·평가 시드·신용 가중치·프롬프트 **섹션 상한**을
> 건드리지 못한다. 상한은 `harness/prompt_budget.SECTION_CAPS`를 복제 없이 재사용하고, 모든 연산이
> 스스로 검사해 넘으면 **`None`**을 돌려준다(절 240·절당 2패치·세대당 3패치·티어 2·출력 200·
> `max_orders` 6..12·cadence 30/50/75·SYSTEM 750). 결정론은 import 계약으로 강제한다 —
> `commandgrid.evals.opeval.reflector`는 `time`·`random`·`os`·`secrets`·`asyncio`·`socket`·`httpx`·
> `openai`·`commandgrid.server`를 import하지 않는다(계약 7개).

### 2.1 비밀·로그 가드레일

1. 키는 `.env`에만. `.env.example`에는 **이름**만.
2. `AgentDescriptor.endpoint_host`에는 호스트만. 경로·쿼리·토큰 금지.
3. 로그에 프롬프트 전문 금지. `snapshot.digest()`, `order_id`, 판정 사유만.
4. 적 텍스트를 로그에 남길 때는 280자·줄바꿈 제거.
5. 키가 새면 회전한다. 이력 재작성은 공개된 것을 되돌리지 못한다.

---

## 3. 툴체인과 명령

```bash
uv sync
uv run pre-commit install
```

| 명령 | 용도 |
|---|---|
| `make check` | lint + typecheck + unit + determinism (커밋 전) |
| `make test` | 전체 T0 테스트 (LLM 없음) |
| `make bench` | 틱 p95·매치 wall-clock 측정 → `bench/*.json` |
| `make evals` | 룰봇 20시드 매치 → `evals/balance.json` (P1-8 밸런스 게이트) |
| `make evals-t0` | Evals T0 스위트 → `evals/report.json`·`evals/report.md` |
| `make evals-t2` | `[T2]` 실측 게이트 (`CG_ALLOW_REAL=1` + `CG_MAX_USD` 필수) |
| `make match` | 기준 시나리오 1매치 헤드리스 실행 |
| `make serve` | 웹 UI |
| `make replay` | 리플레이 검증 |
| `make spec-check` | SPEC 코드 블록 검증 (`scripts/verify_spec.py`) — 추출 패키지로 스모크 테스트 |
| `uv run python scripts/regen_golden.py` | 결정론 기준선 재생성(의도된 해시 변경 시) · `--check`는 비교만 |
| `make web` | 웹 UI 타입체크·단위 테스트·빌드 (`cd web && npm ci && npm run typecheck && npm run test && npm run build`) |
| `make serve` / `make replay` | 웹 UI 포함 서버·리플레이 서버 |
| `make test-real` | LLM 실측 (비용 발생, `CG_ALLOW_REAL=1` + 예산 상한 필수) |

```toml
# pyproject.toml 기준값
[project]
name = "commandgrid"
requires-python = ">=3.12"
dependencies = [
  "pydantic>=2.9",
  "fastapi>=0.115",
  "uvicorn[standard]>=0.30",
  "typer>=0.12",
  # "openai>=1.40" 은 LLM 어댑터를 도입하는 Phase 2에서 추가한다 (D-4)
]

[dependency-groups]
dev = ["pytest>=8", "pytest-asyncio>=0.24", "httpx>=0.27", "ruff>=0.6", "mypy>=1.11", "import-linter>=2.0"]

[dependency-groups]
dev = ["pytest>=8", "pytest-asyncio>=0.24", "ruff>=0.6", "mypy>=1.11", "import-linter>=2.0", "pre-commit>=3.8"]

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "W", "I", "UP", "B", "SIM", "RET", "PTH", "ASYNC", "PGH", "RUF"]

[tool.mypy]
python_version = "3.12"
strict = true
warn_unreachable = true
plugins = ["pydantic.mypy"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
markers = ["determinism: 해시 회귀", "slow: 10초 이상", "real: 실제 LLM 호출"]
addopts = "-q --strict-markers"
```

---

## 4. 모듈 경계

```text
server ──► harness ──► core
             │  ▲
             ▼  │
           agents ┘
web (정적, 서버 API만)
scenarios ──► core
```

`pyproject.toml`의 `[tool.importlinter]`:

```toml
[tool.importlinter]
root_packages = ["commandgrid"]
include_external_packages = true

[[tool.importlinter.contracts]]
name = "core must not know about adapters, harness, server, or the network"
type = "forbidden"
source_modules = ["commandgrid.core"]
forbidden_modules = ["commandgrid.agents", "commandgrid.harness", "commandgrid.server",
                     "fastapi", "uvicorn", "typer", "httpx"]

[[tool.importlinter.contracts]]
name = "adapters must not depend on harness or server"
type = "forbidden"
source_modules = ["commandgrid.agents"]
forbidden_modules = ["fastapi", "uvicorn", "commandgrid.harness", "commandgrid.server"]

[[tool.importlinter.contracts]]
name = "harness must not depend on the server"
type = "forbidden"
source_modules = ["commandgrid.harness"]
forbidden_modules = ["fastapi", "uvicorn", "commandgrid.server"]

[[tool.importlinter.contracts]]
name = "evals must not depend on the server"
type = "forbidden"
source_modules = ["commandgrid.evals"]
forbidden_modules = ["fastapi", "uvicorn", "commandgrid.server"]

[[tool.importlinter.contracts]]
name = "scenarios are data only"
type = "forbidden"
source_modules = ["commandgrid.scenarios"]
forbidden_modules = ["commandgrid.agents", "commandgrid.harness", "commandgrid.server"]

# N-23 — 리플렉터의 진단·제안은 결정론이다 (P4-7)
[[tool.importlinter.contracts]]
name = "the reflector is deterministic (no clock, randomness, env or network)"
type = "forbidden"
source_modules = ["commandgrid.evals.opeval.reflector"]
forbidden_modules = ["time", "random", "os", "secrets", "asyncio", "socket", "httpx", "openai",
                     "commandgrid.server"]

# N-22 — 모멘트 라우터는 순수 함수다 (P4-4)
[[tool.importlinter.contracts]]
name = "the moment router is a pure function (no clock, randomness, env or network)"
type = "forbidden"
source_modules = ["commandgrid.agents.league.router"]
forbidden_modules = ["time", "random", "os", "secrets", "asyncio", "socket", "httpx",
                     "openai", "commandgrid.harness", "commandgrid.server"]
```

> **N-25의 강제 수단은 import-linter가 아니라 bake 가드 테스트다.** 함수 호출 단위("카탈로그 조회
> 함수 금지")는 import 계약으로 표현할 수 없다. 그래서 `core/tick`·`core/units`·`core/orders`·
> `core/snapshot`이 `core/ontology`의 **타입**(`Capability`·`UnitKind`)을 import하는 것은 허용하고,
> 조회 메서드 호출은 `tests/determinism/test_bake_guard.py`가 카탈로그를 봉인한 채 1,000틱·판정
> 200건을 돌려 막는다. 새 조회 경로를 만들면 그 테스트가 먼저 깨진다.
>
> 계약 코드는 Phase 1-A에서 `design/contract/` → `src/commandgrid/`로 승격됐다.
> `design/contract/`는 Phase 0 기록으로 남기고, `scripts/verify_spec.py`는 이제 SPEC 블록을
> `src/commandgrid`와 비교한다.
>
> Phase 1-B-1부터 verify_spec은 계층을 나눈다: `core/`·`scenarios/`·`agents/`는 모든 모듈이
> SPEC 코드 블록과 바이트 단위로 같아야 하고, `harness/`·`server/`·`cli.py`는 스크립트의
> `RUNTIME_MODULES`에 등재되어야 한다. 런타임 계층 계약은 SPEC §7.6과 테스트가 지킨다.

| 모듈 | 하는 일 | **하지 않는 일** |
|---|---|---|
| `core/` | 상태·규칙·틱·검증·해시 · **카탈로그 → bake 테이블 컴파일** | 모델 호출, 파일 쓰기, 클록, 설정 로딩 |
| `scenarios/` | 전장 데이터·편성·목표 | 규칙 구현, 엔진 상태 변경 |
| `agents/` | 룰봇·LLM·인간 브리지 | 세계 직접 수정, 명령 집행 |
| `harness/` | 틱 클록, 스케줄, 전달, 예산, **티어 라우팅 배관**, 아티팩트 | 규칙 재구현, 라우팅 **판정** |
| `agents/league/` | 순수 결정 모듈 — 모멘트 라우터(`RouterContext` → `TierPlan`) · COA 봉투 검증(`Coa` → `CoaVerdict`) | 세계 읽기, 클록·환경변수·네트워크 |
| `evals/` | 스위트 실행·§8.2 지표·비교 리포트·`[T2]` 게이트 | 시뮬레이션 계산, 서버 의존 |
| `server/` | HTTP/WS, 수명주기, 관전 팬아웃 | 시뮬레이션 계산 |
| `web/` | 렌더·입력·상태 보관(보간) | 규칙·판정·사거리 계산 |

---

## 5. 코드 규칙

### 5.1 타입과 모델

- 공개 함수는 파라미터·반환 모두 주석. `Any`는 경계(LLM 응답 파싱)에서만, 즉시 좁힌다.
- 모델은 pydantic v2, 상태·계약은 `ConfigDict(frozen=True, extra="forbid")`.
- ID는 패턴으로 강제한다(`BLU-INF-101`). 문자열 검증을 테스트에 맡기지 않는다.
- `Optional[X]` 대신 `X | None`.

### 5.2 정수와 결정론

```python
# ❌ 금지: float 상태
unit.strength -= 0.03

# ❌ 금지: 전역 RNG
damage = random.randint(1, 10)

# ✅ 정수 + 카운터 RNG
damage = max(1, mitigated // 300)
roll = counter_uniform(seed, tick, "direct_fire", attacker_id, defender_id) % 1000
```

- `float`는 설정·리포트·벤치마크에만. `WorldState`·`Order`·`Snapshot`에는 없다.
- 나눗셈은 정수 나눗셈(`//`)만. 반올림이 필요하면 `(a + b//2) // b`.
- `sum()`·`min()`·`max()`의 입력 순서를 정렬해 고정한다.

### 5.3 async·실시간

- 엔진 `step()`은 **동기**다. 비동기는 하네스·어댑터에만.
- 어댑터 호출에는 항상 타임아웃. 초과 시 `asyncio.CancelledError`를 삼키지 말고 기록 후 폐기.
- `time.sleep`, 동기 `httpx.get` 금지(`ASYNC` 린트).
- 틱 루프에서 `await` 금지. 엔진은 절대 기다리지 않는다.

### 5.4 예외

- `except Exception: pass` 금지.
- 경계(어댑터 응답·명령 파싱)에서만 잡고, **거부 사유를 데이터로** 남긴다(`OrderVerdict`).
- 예외는 우리 잘못에만. 사용자·모델 입력 오류는 verdict/diagnostic.

### 5.5 로깅

- JSON lines. 필드: `ts, match_id, tick, side, unit_id, order_id, event, reason, latency_ms`.
- `print()` 금지(CLI 출력은 `typer.echo`).
- 프롬프트·적 텍스트·키 금지.

### 5.6 이름

- 모듈: `core/supply.py`, `agents/rulebot.py` (소문자).
- 이벤트: `COMMS_SEVERED`, `MSR_INTERDICTED` (대문자 스네이크).
- 테스트: `test_{대상}_{조건}_{기대}` 예: `test_validate_order_human_lock_rejected`.

---

## 6. 검증 원칙 — 모의 성공은 통과가 아니다

### 6.1 증거 3계층

| 계층 | 무엇을 검증 | 어디서 | 표기 |
|---|---|---|---|
| **T0** | 구조·결정론·리플레이·UI 동작 (LLM 없음) | unit/integration/determinism/e2e | `[T0]` |
| **T1** | 과거 명령 로그 재생 회귀 | `replay_orders`, `cg replay verify` | `[T1]` |
| **T2** | 실제 LLM으로 얻은 승률·지연·토큰 | `make test-real`, evals | `[T2]` |

- T0로 말할 수 있는 것은 **"구조가 맞다"** 까지다. "승률 62%"는 T0에서 절대 말하지 않는다.
- SPEC에서 `[T2]`로 표시된 AC는 T2 증거 없이 완료 처리 불가.
- 모든 수치에 **n(시드·매치 수)** 과 조건(모델·시드 범위)을 붙인다.

### 6.2 "완료"의 정의 (DoD)

작업 하나를 끝냈다고 말하려면 9개 전부:

1. `make check` 통과 (ruff, mypy --strict, unit, determinism).
2. 새 동작에 테스트가 있다. 버그 수정이면 **재현 테스트가 먼저** 있다.
3. 증거 파일 경로를 말할 수 있다 (`bench/…`, `runs/…`, `evals/…`).
4. `[T2]` 항목이면 실제 모델 매치 아티팩트가 있다.
5. 실패 경로를 실제로 돌려 봤다 (타임아웃, 명령 거부, 통신 두절 중 최소 1개).
6. 로그·리포트에 비밀·적 텍스트가 없다.
7. SPEC과 다르게 구현했다면 차이와 이유를 PR 본문에 적었다.
8. 재현 명령 1줄로 같은 결과가 나온다.
9. 남은 일은 이슈로 만들었다.

### 6.3 실패를 성공으로 계산하지 않는 구체 규칙

| 상황 | ❌ 잘못된 처리 | ✅ 올바른 처리 |
|---|---|---|
| LLM 타임아웃 | 그 관측 건너뛰고 "정상" | `decision_timeout` 계상, 부대는 마지막 태스크 지속 |
| 스키마 위반 응답 | 조용히 버림 | `order_validity`에 계상, 재요청 1회, 사유 기록 |
| 명령 거부 | 무시 | `orders.jsonl`에 사유, 지표에 반영 |
| 룰봇 매치 승리 | "모델 성능" | `[T0]` 구조 증거로만 |
| LLM 스텁 응답 | "연동 확인 = 성능" | 연동(T0)일 뿐. 성능 수치 없음 |
| 리플레이 불일치 | "환경 문제" | 첫 불일치 틱·해시 기록, 원인 규명 전 완료 불가 |
| 밸런스 조정 후 | 이전 승률과 비교 | 계수 변경 기록 + 새 기준선으로 재측정 |
| 일부 시드만 실행 | 성공한 것만 평균 | n을 실제 실행 수로 기록 |

### 6.4 결정론 검증 규약

```python
# tests/determinism/test_hash_stability.py (개념)
def test_same_seed_same_hash() -> None:
    a, _ = run_ticks(build_beachhead_scenario(seed=7), bots(), 600)
    b, _ = run_ticks(build_beachhead_scenario(seed=7), bots(), 600)
    assert a.state_hash() == b.state_hash()


def test_different_seed_differs() -> None:
    a, _ = run_ticks(build_beachhead_scenario(seed=7), bots(), 600)
    c, _ = run_ticks(build_beachhead_scenario(seed=11), bots(), 600)
    assert a.state_hash() != c.state_hash()
```

- 결정론 기준선은 시나리오별 두 파일이다: `golden/hashes.json`(`sc-east-coast-01`),
  `golden/ridge-defense.json`(`sc-ridge-defense-01`). 시나리오를 추가하면 기준선도 추가한다.
- 의도적 변경이면 PR에 이유를 쓰고 `uv run python scripts/regen_golden.py`로 갱신한다.
- 계수·카탈로그 변경 PR은 **해시 기준선 갱신을 포함**해야 한다(안 하면 CI 실패).
- 온톨로지 카탈로그가 상태에 들어가므로 **데이터 한 줄만 바꿔도 해시가 바뀐다**. 그래서 사거리·전투력을
  옮기는 리팩터는 `test_catalog_migration_preserved_behaviour`(카탈로그를 뺀 해시 == 이전 기준선)로
  동작 불변을 증명한다.
- **해시 계약 v2(P4-0)**: `state_hash` 입력 = 상태 본문 + `ontology_hash` + `bake_hash` +
  `hash_contract_version=2`. 카탈로그 본문은 넣지 않는다. 구조·순서·계수를 바꾸지 않는 리팩터는
  `tests/determinism/test_hash_contract_v2.py`와 bake 지문 테스트로 확인하고, 기준선 파일은
  **한 번만** 갱신한다(갱신 전후 해시를 PR 본문에 적는다 — AGENTS §6.4, H-1~H-4).
- `bake_hash`가 바뀌면 "카탈로그는 같은데 엔진 수치 해석이 달라졌다"는 뜻이다. 리플레이 검증이 그
  사유로 멈추므로, 의도된 변경이면 `bake_version`을 올리고 PR 본문에 적는다.

### 6.5 LLM 실측 규약

```python
# tests/real/conftest.py (개념)
@pytest.fixture(scope="session", autouse=True)
def _guard() -> None:
    if os.environ.get("CG_ALLOW_REAL") != "1":
        pytest.skip("real model tests need CG_ALLOW_REAL=1")
    if "CG_MAX_USD" not in os.environ:
        pytest.fail("set CG_MAX_USD to cap spend")
```

- 실측은 진영당 예산 상한 필수. 결과는 `runs/real/{timestamp}/`에 남기고 **커밋하지 않는다**.
- PR CI는 T0만 돈다. **PR 초록불은 실측 통과가 아니다.** 이 문장을 PR 템플릿에 넣는다.

---

## 7. 작업 단위와 PR

### 7.1 브랜치·커밋

```text
feat/core-msr-interdiction
fix/determinism-dict-order
feat/agents-openai-adapter
test/balance-20-seeds
docs/spec-order-schema
```

Conventional Commits. 본문에 무엇을 왜.

```text
feat(core): add MSR interdiction decay

Interdiction rises from enemy artillery and decays 1/tick. Status thresholds
are contract (OPEN>=600, DEGRADED>=200); changing them breaks replay hashes.
```

### 7.2 PR 분할

- 한 PR = 한 관심사. 400줄 초과면 쪼갠다(N-20 — 테스트·데이터 제외 비테스트 코드 기준).
- **N-20 소급 적용 금지·향후 분할 기준**: 과거 PR #14(P4-6, `src/`+`web/src/` +2,063줄)·#15(P4-7, +1,916줄)·
  #16(P4-8, +4,335줄)·#17(P4-9, +2,406줄)은 N-20을 초과했으나 **소급해 분할하거나 머지 이력을 바꾸지 않는다**
  (PR #18은 +137줄로 준수). 이후 PR은 착수 전 관심사별로 나누고, 구현 중 비테스트·비데이터 변경이 400줄을
  넘으면 **계약 → 구현 → 실측/검증 순서로 PR을 나눠 먼저 머지**한 뒤 다음 관심사를 올린다. 사용자가 여러
  관심사를 한 PR로 묶도록 명시한 경우에만 예외로 하며, 그 사유를 PR 본문 `SPEC과 다른 점`에 적는다.
- **절대 섞지 않는다**: 계약(스키마) 변경 + 밸런스 계수 / 리팩터 + 동작 변경 / 시나리오 데이터 + 엔진 규칙.
- 큰 기능은 "계약 PR → 구현 PR → 실측 PR".

### 7.3 PR 템플릿

```markdown
## 무엇을
(한 문단)

## 왜
SPEC 절: §X.Y / AC: P?-?

## 검증
- [ ] `make check` 통과
- [ ] 새/수정 테스트: (경로)
- [ ] 증거: (bench/…, runs/…, evals/…)
- [ ] `[T2]` 항목이면 실제 모델 매치 아티팩트: (경로)
- [ ] 실패 경로 1개 실제 실행: (무엇)
- [ ] 결정론 영향: 해시 기준선 갱신 여부
- [ ] PR CI 초록불은 실측 통과가 아님을 확인

## SPEC과 다른 점
(없으면 "없음")

## 남은 일
(이슈)
```

### 7.4 리뷰 순서

1. **경계**: core에 모델·I/O·클록이 들어오지 않았나?
2. **결정론**: float, dict 순서, 전역 RNG, 벽시계가 없나?
3. **정보 비대칭**: 적 정보가 스냅샷으로 새지 않나?
4. **실패 경로**: 거부·타임아웃이 성공으로 계산되지 않나?
5. **계약**: SPEC과 어긋나지 않나? 어긋나면 어느 쪽을 고치나?
6. **크기**: 쪼갤 수 있나?

---

## 8. 안티패턴 (보면 반려)

| 안티패턴 | 왜 나쁜가 | 대신 |
|---|---|---|
| `core/`에서 `httpx`/`openai` import | 모델 비의존 붕괴 | `agents/`로 |
| 엔진에서 `asyncio.sleep(0.1)` | 틱은 하네스가 소유 | 하네스 클록 |
| 명령을 엔진이 직접 해석해 유닛 필드 수정 | 검증·로그 우회 | `validate_order` → 집행 |
| 스냅샷에 적 `strength` 포함 | 정보 비대칭 붕괴 | 접촉 추정치만 |
| 적 `rationale`을 프롬프트에 삽입 | 프롬프트 주입 | 제외 |
| `float` 피해 계산 | 리플레이 불일치 | 정수·천분율 |
| `dict` 순회로 부대 처리 | 해시 불안정 | `sorted()` |
| LLM 응답을 신뢰해 바로 집행 | 잘못된 명령·치트 | `parse_order` + `validate_order` |
| 테스트에서 실제 모델 호출 | 비용·비결정성 | `-m real` 분리 |
| 룰봇 승률을 성능으로 표기 | 제품 주장 훼손 | `[T0]` 구조 증거 |
| 밸런스 계수를 리팩터 PR에 섞기 | 비교 불가 | 별도 PR + 기준선 갱신 |
| 웹에서 유닛 위치를 자체 보간해 판정 | 서버·클라 불일치 | 서버 상태만 그린다 |

---

## 9. 자주 하는 작업 레시피

### 9.1 새 Order 종류 추가 (예: `smoke`)

1. SPEC §4.7 표에 행을 추가하고 필드·거부 사유를 정한다 (**문서 먼저**).
2. `core/orders.py`: `XOrder(OrderBase)` + `kind: Literal["x"]` + `Order` 유니온에 추가.
3. `validate_order`에 플랫폼·국면·사거리 검증 추가. 새 `RejectReason`이면 목록에 추가.
4. `core/tick.py` P0에 집행 의미 구현(즉시 효과인지 태스크인지 명시).
5. 테스트: 직렬화 왕복 1, 수락 1, 거부 1, 집행 1.
6. `build_snapshot`의 `allowed_orders`에 역할별로 추가.
7. SPEC §4.7 판정 매트릭스 갱신.

### 9.2 새 병과 추가 (예: `MLRS`)

1. SPEC §2.3 표에 행을 추가하고, **`src/commandgrid/data/ontology.json`의 `unit_types`에 항목**을 넣는다
   (전투력·기동·관측·무기·능력·제약). `core/units.py`에 수치를 적지 않는다.
2. `core/ontology.py`의 `UnitKind` Literal과 `UNIT_KINDS`에 이름을 더한다 — 카탈로그가 모든 병종을
   정의하지 않으면 `_validate_coverage`가 거부한다.
3. 필요한 무기·능력이 없으면 `weapons`/`capabilities`에 먼저 추가한다. 능력이 엔진 규칙을 열어야 하면
   `orders.validate_order`(플랫폼 판정)와 `tick.py`(집행)를 함께 본다 — 판정과 집행이 같은 사거리를
   쓰도록 `capability_range`/`fire_reach`를 거친다.
4. `scenario` 팩토리에 편성 예시 추가.
5. 테스트: `tests/unit/test_ontology.py`의 표(전투력·기동·관측) 1줄씩 + 카탈로그 지문 갱신.
6. 밸런스 영향이면 별도 PR(N-17) + `BALANCE.md`.

### 9.3 새 모델 어댑터 (D-4)

1. OpenAI 호환이면 **코드 변경 없음**: `match.toml`에 `model`, `base_url_env`만 추가하거나
   CLI에서 `--blue-agent llm[:MODEL][@BASE_URL]`을 준다. **제공자 이름은 코드·설정·선택자 어디에도
   넣지 않는다**(D-4) — 엔드포인트는 `CG_LLM_BASE_URL`(또는 진영별 `CG_BLUE_LLM_*`/`CG_RED_LLM_*`),
   키는 `CG_LLM_API_KEY`, 모델은 선택자나 `CG_LLM_MODEL`이 고른다.
2. 비호환이면 `agents/`에 새 어댑터 클래스. `AgentAdapter`/`AsyncAgentAdapter` 구현.
   기준 구현은 `agents/llm.py` — 정적 prefix 고정(§SPEC 3.7), 봉투 채우기, JSON 복구, 사용량 보고를
   그대로 베끼면 된다.
3. `AgentDescriptor`에 모델·호스트 기록. 키는 `.env`만. 엔드포인트를 직접 주면 키는 생략 가능하다.
4. 계약 테스트: 로컬 스텁 HTTP 서버로 **실제 SDK 왕복**(`tests/unit/test_llm_adapter.py` 참고),
   스키마 위반 1회 재요청, 타임아웃 시 `TimeoutError`, 사용량(캐시 토큰 포함) 계상.
5. 실측은 `CG_ALLOW_REAL=1` + 예산 상한, `[T2]`. **스텁 왕복은 연동(T0)일 뿐 성능이 아니다.**

### 9.4 새 시나리오 (엔진 변경 금지)

1. `scenarios/`에 팩토리 추가. `WorldState`를 만들 뿐 규칙을 건드리지 않는다.
2. 지형·편성·목표·MSR·소티 예산·국면 길이를 데이터로.
3. 검증: 로드 → 27,000틱 완주(T0), 룰봇 n=20 밸런스 게이트.
4. SPEC §2.7 표에 추가.

### 9.5 `protocol_version` 올리기

1. 왜 필요한지 이슈에 적는다. **대부분의 경우 필요 없다** — 필드 추가는 기본값으로 해결.
2. 의미 변경(단위·계수·순서·임계값)이면 반드시 올린다: 리플레이 호환성이 깨진다.
3. `core/ids.py`의 `PROTOCOL_VERSION`, 골든 해시 재생성, SPEC §4.0 갱신.
4. 과거 리플레이와 비교 불가임을 리포트에 명시.

### 9.6b 온톨로지 카탈로그 수정 (사거리·전투력·상성)

1. `src/commandgrid/data/ontology.json`만 고친다. 엔진 코드에 수치를 다시 적지 않는다.
2. 값 변경은 밸런스 변경이다 → 별도 PR(N-17) + `BALANCE.md` + `evals/balance.json` 재측정.
3. 해시가 바뀐다 → `uv run python scripts/regen_golden.py`로 두 기준선을 갱신하고 PR 본문에 이유를 쓴다.
4. `tests/unit/test_ontology.py::test_catalog_hash_is_stable_and_pinned`의 고정 지문을 새 값으로 바꾼다
   — 데이터 변경이 조용히 지나가지 않게 하는 장치다.
5. 두 시나리오가 같은 카탈로그를 공유하므로 **한 번 고치면 두 전장이 같이 움직인다**. 한 전장만
   바꾸려면 새 카탈로그 문서를 만들어 그 시나리오에만 주입한다(`load_catalog_text`).

### 9.6 프롬프트(prefix) 변경

1. prefix는 **경기 중 불변**이다. 바꾸려면 새 버전으로 취급한다.
2. `static_context_id` 입력(프로토콜·시나리오·지형)에 영향이 없는지 확인.
3. 변경 전후 토큰·캐시 히트율·`order_validity`를 `[T2]`로 비교한다.
4. 적 텍스트가 들어가지 않았는지 N-12 테스트.

---

## 10. 에이전트 행동 규칙

### 10.1 작업 순서 (건너뛰지 않는다)

```text
1. 탐색  — SPEC 절, 기존 테스트, design/contract의 실행 코드를 읽는다. 추측 금지.
2. 계획  — docs/plan/{issue}.md 5줄: 목표 / 건드릴 파일 / 테스트 / 검증 명령 / 위험.
3. 계약  — 타입·인터페이스·거부 사유를 먼저 쓰고, 실패하는 테스트를 만든다.
4. 구현  — 작게. 한 계층씩. core → agents → harness → server → web.
5. 검증  — make check → 해당 계층 테스트 → (필요시) bench / 1매치.
6. 보고  — §11 템플릿.
```

### 10.2 멈춰야 하는 순간

다음을 발견하면 **진행하지 말고 멈춰서 묻는다.**

- SPEC이 두 가지로 읽히고, 선택에 따라 명령 스키마·승리 조건·해시가 달라진다.
- 새 의존성이 필요하다 (`uv add` 전 승인).
- 밸런스 계수를 바꿔야 게임이 성립한다 (P1-8 실패) — 계수·근거·대안 2개를 함께.
- `protocol_version`을 올려야 한다 (리플레이 호환성 포기).
- 실측 비용이 예산 상한을 넘을 것 같다.
- 리플레이가 재현되지 않는다 (기준을 낮추지 않는다).

멈출 때는 **무엇이 막혔는지 / 지금까지 확인한 것 / 선택지 2개와 추천**을 함께 적는다.

### 10.3 하면 안 되는 것

- 테스트를 통과시키려고 assertion을 약하게 만들기.
- 룰봇·스텁 결과를 `[T2]`로 승격하기.
- 실패한 실측을 "환경 문제"로 규정하고 넘어가기.
- 리플레이 해시 기준선을 이유 없이 갱신하기.
- SPEC을 조용히 고치기 (PR 본문에 "계약 변경" 절).
- 웹에서 규칙을 재구현해 서버와 다르게 동작시키기.

### 10.4 범위 감각

- "일단 돌아가게"보다 **"같은 시드에 같은 결과"** 가 이 제품의 핵심이다.
- Phase를 건너뛰지 않는다. Phase 1의 밸런스·결정성 없이 Phase 2 승률은 의미가 없다.
- 같은 방법으로 30분 이상 막히면 다른 경로를 찾거나 §10.2로 멈춘다.

---

## 11. 완료 보고 템플릿

```markdown
### 완료: {작업 이름}

**결과**: (한 문장. 무엇이 이제 가능해졌나)

**증거**
| 항목 | 값 | 계층 | 경로 |
|---|---|---|---|
| 틱 p95 (18부대) | 0.95~1.04 ms | T0 | bench/tick_bench.json |
| 룰봇 매치 n=20 승률 | 55% (CI …) | T0 | evals/balance.json |

**검증한 것**
- (명령 + 결과 요약)

**검증하지 못한 것 / 가정**
- (예: 120부대 성능 미측정 — Phase 1)

**SPEC과 다른 점**
- 없음 / (내용 + SPEC 수정 필요 여부)

**다음**
- (한 줄)
```

빈칸이 남아 있으면 작업은 끝난 것이 아니다.

---

## 12. 자주 틀리는 것

1. **`Sector`는 500 m 칸**이다. 픽셀·미터 좌표를 섞지 않는다. 거리는 `chebyshev`(관측·사거리)와 `manhattan`(이동)을 구분한다.
2. **천분율**: `strength=1000`이 100%다. `1.0`이 아니다.
3. **아군은 정확히, 적은 추정으로.** 스냅샷에 적 ID·편성률이 들어가면 그 순간 벤치마크가 무의미해진다.
4. **통신 두절은 명령을 막지, 부대를 멈추지 않는다.** 부대는 마지막 태스크를 계속한다.
5. **인간도 통신을 우회하지 않는다**(H-1). 재밍 앞에서 인간은 특권이 없다.
6. **포병 사거리는 8 sector(4 km)**. 사거리 밖 지원사격은 `OUT_OF_RANGE`로 거부된다.
7. **AEW는 통신 중계다.** 격추되면 지상이 `SEVERED`로 떨어진다 — 이 인과가 게임의 핵심 장면이다.
8. **해시는 상태 전체**다. 필드 하나를 추가하면 해시가 바뀐다(의도된 변경이면 기록).
9. **`run_ticks`는 기준 하네스**다. 실서비스 하네스는 별도이며, 여기에 기능을 더하지 않는다.
10. **P1-8 밸런스 게이트는 통과했으나 45분 완주·LLM 밸런스는 별개다.** `evals/balance.json`은 룰봇 n=20
    (시드 7~26, 최대 27,000틱)에서 BLUE 승률 **0.50**(BLUE 10 : RED 10, `in_20_80_band: true`)으로 P1-8의
    20~80% 밴드를 통과했다. 다만 평균 종료가 약 6,018틱의 **전멸**이라 45분 완주 조건은 아직 충족하지 못한다
    (SPEC §12.3). 룰봇 승률 0.50을 LLM 성능(N-15)이나 장시간 균형의 증거로 인용하지 않는다.
11. **수치는 카탈로그에 있다.** `core/`에 사거리·전투력·기동 상수를 새로 만들지 않는다 — 병종 이름으로
    분기하려는 순간이 카탈로그에 능력을 더해야 하는 순간이다(`range_for(kind, capability)`).
12. **bake 테이블은 상태가 아니다.** `WorldState.baked`는 직렬화·해시에 들어가지 않고, 해시에는 지문
    (`ontology_hash`·`bake_hash`)만 들어간다. 새 수치가 필요하면 카탈로그에 더하고 `bake()`가 그
    테이블을 만들게 한다 — `step()`에서 `world.ontology`를 다시 읽지 않는다(N-25).
13. **`data/ontology.json`은 패키지 데이터다.** `core/`가 이 파일을 읽으면 N-5 위반이다. 읽는 곳은
    `scenarios/ontology.py` 하나이고 `importlib.resources`로 정적 1회 로드한다. `verify_spec.py`가
    추출 패키지에 이 파일을 복사하므로 스모크 테스트도 같은 데이터를 본다.
