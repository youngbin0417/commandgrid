# Phase 4 P4-6 — COA 봉투 · 승인 큐 A-0/A-1/A-2 · `routing.jsonl` 연동 (계획·결과, 2026-12-16)

- **목표**: 지휘 결정을 **COA(Course of Action) 하나**로 구조화하고(의도·작전목록·근거·리스크·기대
  MOE·승인요구, 설계 §4.3), 고영향 작전은 오퍼레이터 승인 없이 엔진에 닿지 않게 한다(N-29, SD-10).
  승인 수준은 `A-0`(관찰 — 모든 COA 승인) / `A-1`(자동 실행 + 사후 검토) / `A-2`(고영향만 사전
  승인, 기본) 셋이고(DQ-10), 보류 항은 `approval_timeout_ticks`(기본 60틱) 뒤 `EXPIRED`로 만료된다.
  결정마다 `runs/{id}/coa.{SIDE}.jsonl` 한 행, 승인·기각·수정·만료는 `runs/{id}/operator.jsonl`
  감사 행이 된다.
- **브랜치 기준**: PR #13이 `MERGED`이므로 `main`(19b1484)에서 `feat/p4-6-coa-approval`을 만든다.
- **번호·용어 메모(브리프 대조)**: 브리프 괄호는 `A-0`(자동 실행)로 적었지만, 설계서 §4.4·§16.2
  **DQ-10**은 `A-0(모두 승인) / A-1(자동+사후) / A-2(고영향만)`이다. 브리프도 "설계서를 정확히 읽고
  그대로 따르라"고 했으므로 **설계서 표기를 따랐다** — A-0가 가장 엄격하고 A-2가 기본이다. 브리프가
  말한 "시간 내 미응답 시 자동/보류"는 `[approval] on_timeout = "expire" | "auto_approve"`로,
  "escalate"는 기각 신호가 라우터의 `operator_override_last`·기각 사유 코드로 올라가는 경로로 구현했다
  (설계 §8.1·§10.3 M-11).
- **건드릴 파일**:
  - 신규 `src/commandgrid/agents/league/coa.py`(계약 계층, SPEC §6.10 코드 블록과 바이트 동일) —
    `Coa`·`CoaAction`·`Rationale`·`Risk`·`parse`·`from_orders`·`validate`·`triggers`, 근거 참조
    무결성(N-28).
  - 신규 `src/commandgrid/harness/approval.py` — `ApprovalSpec`(정책·타임아웃·트리거·ROE 구역),
    `ApprovalQueue`(보류·승인·기각·수정·만료·감사), `CoaBook`(`coa.{SIDE}.jsonl`),
    `verify_approval`(감사 행 수 == 보류 수), `metrics.approval`.
  - 수정 `harness/scheduler.py`(어댑터 COA 회수 `take_coa`·게이트 적용·`approval_pending` 실연결·
    `operator_override_last` 신호), `harness/routing.py`(`coa_id`·`coa_actions`·`coa_rationale`·
    `coa_risk`·`approval_required`·`approval_held`), `harness/router.py`(`source="approval"` —
    승인된 항은 잠그지 않는다), `harness/credit.py`(결정 행에 `approval_*`), `harness/runner.py`
    (`[approval]` 설정·큐·승인 API·아티팩트·`metrics.approval`·`manifest.approval`),
    `harness/artifacts.py`(`coa.{SIDE}.jsonl`·`operator.jsonl`), `harness/verify.py`,
    `harness/__init__.py`, `server/human_api.py`·`server/app.py`(`GET /matches/{id}/coa`,
    `POST /matches/{id}/approval`), `cli.py`(`cg replay approval`), `agents/llm.py`(응답이 COA
    봉투여도 받는다 — 설계 §4.12 전환기 호환), `scripts/verify_spec.py`(런타임 등재).
  - 문서 `SPEC.md`(§6.10·§7.3·§7.6·§8.6·§10 P4-6·§12.10), `AGENTS.md`(현재 단계), `README.md`,
    `docs/design/self-evolving-agent-league.md`(§13 P4-6 상태).
- **테스트**:
  - `tests/unit/test_league_coa.py` — 근거 실재성(없는 id 거부·조용한 삭제 금지), `ref` 없는 action,
    근거 0개일 때 `coverage=0`, 알 수 없는 명령 종류·남의 부대, `max_orders` 초과 절단, 같은 부대
    중복 명령 정리, ROE 구역 화력 강제, 트리거 6종 판정, 배열 응답 호환(`coa_id` 자동 부여).
  - `tests/unit/test_harness_approval.py` — A-0/A-1/A-2 분기, 미보류 즉시 실행, 만료(60틱) 결정론,
    승인·기각·수정 감사 행, 감사 행 수 == 보류 수, `on_timeout=auto_approve`, 예약대 첫 투입,
    우선순위 변경 통보, `metrics.approval`.
  - `tests/unit/test_harness_approval_router.py` — `approval_pending` 실연결(대기 중 `deep` 금지),
    기각 뒤 `operator_override_last` 긴급도 항.
  - `tests/integration/test_approval_match.py` — A-2 매치에서 보류→만료 감사, 승인 주입 실행,
    `routing.jsonl`의 `coa_id`/`approval_*` 조인, `cg replay approval`, 같은 시드 두 판
    `coa.{SIDE}.jsonl`·`operator.jsonl` 바이트 동일, API `GET /coa`·`POST /approval`.
- **검증 명령**: `uv run pytest` → `uv run ruff check .` → `uv run ruff format --check .` →
  `uv run mypy --strict src` → `uv run lint-imports` → `uv run python scripts/verify_spec.py`.
- **위험**:
  1. **벽시계가 감사 행에 들어가면 재현이 깨진다** — 행에는 `latency_ticks`만 싣고, 벽시계 지연은
     `metrics.approval.latency_ms_p95`(지표)에만 둔다. 헤드리스 판에는 오퍼레이터가 없으므로 감사
     행은 `held`·`expired`·`auto_approved`·`notice`뿐이고 전부 틱으로 결정된다.
  2. **보류 항을 결정의 명령에 남기면 조인이 깨진다** — 보류 항은 라우팅·신용·`orders.jsonl`에서
     빠지고(아직 발행되지 않았다), `approval_held` 수로만 남는다. 그래야 `cg replay credit` 재계산이
     저장 바이트와 계속 일치한다.
  3. **기본값이 룰봇 교전을 바꾼다** — A-2 기본 + 60틱 만료는 오퍼레이터 없는 헤드리스 판에서
     소티·재밍 같은 고영향 항을 **버린다**(설계 R-24의 비용). 코어 기준선(`run_ticks`)·밸런스
     게이트는 코어 경로라 영향이 없고, 하네스 실측치는 이 문서에 새 값으로 적는다. A-1은 그 비용이
     없는 대조군이다.
  4. **승인 항을 HUMAN 명령으로 넣으면 부대가 잠긴다** — 승인은 "AI 계획을 허가"하는 것이지
     오퍼레이터가 조종을 인수하는 것이 아니다(H-2). `issuer=HUMAN`·`priority=0`은 유지하되
     라우팅 source를 `approval`로 두어 잠금을 걸지 않는다.
  5. **`core/` 0줄** — COA·승인은 전부 `agents/`·`harness/`·`server/`에 있다. `golden/*` 불변.

## 결과 (2026-12-16)

**한 줄**: 지휘 결정이 `coa_id`를 가진 COA 봉투(의도·작전목록·근거·리스크·승인요구)로 남고, 하네스가
트리거 6종을 판정해 고영향 항을 정책 `A-0`/`A-1`/`A-2`로 붙잡으며, 보류 항은 `approval_timeout_ticks`
뒤 `EXPIRED`로 닫혀 `operator.jsonl` 감사 행과 1:1로 맞는다. `routing.jsonl`에 `coa_id`·`approval_*`가
붙고 `RouterContext.approval_pending`이 실값으로 연결된다. `core/` 변경 **0줄**, `golden/*` 불변,
레거시 3좌석 대조군 해시 불변.

**계약**
- **COA**(`agents/league/coa.py`, 계약 계층 — SPEC §6.10 코드 블록과 바이트 동일): `coa_id`는
  `coa-{tick:06d}-{decision_seq+1:02d}`로 **하네스가 정한다**. `intent`(≤160자, 우선순위 `kind:id`
  1~3개) · `actions`(기존 명령 스키마 + `ref`, ≤12) · `rationale`(1~5, 종류 8종, `ref`는 COP·baked
  실재) · `risk`(low/moderate/high + drivers ≤3) · `expected_moe`(−1000..1000) · `confidence_milli` ·
  `approval`. 검증 순서는 §4.3 그대로 — 스키마 → 허용 명령·부대 → 근거 실재성(버린 것만 계상) →
  ROE 강제 → `max_orders` 절단(낮은 우선순위부터) → 같은 부대 중복 정리(마지막 승). 배열 응답은
  `from_orders`가 `coa_id`만 붙이고 근거는 **비워 둔다**(지어내지 않는다, `coverage=0`).
- **트리거**(`triggers_by_action`·`coa_triggers`, 순수): `fires_in_restricted_zone`(제한 구역 화력) ·
  `sortie_commit` · `ew_jamming` · `formation_withdraw`(같은 제대 철수 ≥2) · `reserve_commit`(예비대
  첫 투입) · `objective_priority_change`(직전 COA 대비, **통보**). **항 단위**로 판정한다 — 포격 하나가
  움직임 명령 셋을 붙잡으면 승인 지연이 지휘 전체를 멈춘다(I-15).
- **정책**(`harness/approval.py`): `A-0` 모든 COA 승인(관찰) / `A-1` 자동 실행 + `auto_approved`
  사후 검토 / `A-2` 고영향만 사전 승인. 만료 기본은 `EXPIRED`(`on_timeout="auto_approve"`로 뒤집기
  가능). 승인·기각·수정은 `(side, coa_id, action_index)` 단위이고, 기각 사유 코드 6종이 기록된다.
- **배관**: `Decision`/`RouteRecord`에 `coa_id`·`coa_actions`·`coa_rationale`·`coa_risk`·
  `approval_required`·`approval_held`·`approval_triggers`, `credit` 행에 `approval_required`·
  `approval_held`(스키마 `decision-trace-v2`). `RouterContext.approval_pending`은 큐의 보류 수,
  `operator_override_last`는 직전 기각 플래그로 연결된다. 승인된 항은 `issuer=HUMAN`·`priority=0`,
  라우팅 source `approval` — **부대 잠금 없음**.
- **산출물**: `coa.BLUE.jsonl`·`coa.RED.jsonl`, `operator.jsonl`, `metrics.approval`, `manifest.approval`.
  감사 행에는 벽시계 값이 없다(`latency_ticks`만) — 같은 시드 두 판이 바이트 동일하다.
- **개입 경로**: `GET /matches/{id}/coa?side=`, `POST /matches/{id}/approval`, `cg replay approval`.
- **LLM 경계**: `agents/llm.py`가 응답의 `actions`도 명령으로 읽고, 봉투 원문을 `take_coa()`로
  하네스에 넘긴다(관측 순서 FIFO) — 모델이 COA를 내면 근거·리스크가 버려지지 않는다.

**실측 (T0, 룰봇·seed 7, 제한 구역 `[[9,7]]`)**

| 실행 | 틱 | 승자 | 수락 | `order_validity` | COA | action | 보류 | 만료 | 사후 |
|---|---|---|---|---|---|---|---|---|---|
| 기본(게이트 꺼짐) | 1,200 | RED | 439 | 0.982 | 48 | 447 | 0 | 0 | 0 |
| `A-1` | 1,200 | RED | 439 | 0.982 | 48 | 447 | 0 | 0 | 26 |
| `A-2` | 1,200 | RED | 420 | 0.993 | 48 | 482 | 59 | 59 | 0 |
| `A-0` | 1,200 | RED | 0 | 1.000 | 48 | 504 | 504 | 504 | 0 |
| `A-2` | 4,284(전멸) | BLUE | 1,001 | 0.669 | 172 | 1,777 | 280 | 280 | 0 |
| 기본(게이트 꺼짐) | 4,293(전멸) | BLUE | 1,109 | 0.688 | 172 | 1,611 | 0 | 0 | 0 |

- `A-1`의 상태 해시는 기본값과 **같다**(`cf5811e05e6f`) — 자동 실행이 집행 틱을 미루지 않는다.
- 같은 시드 두 판: 상태 해시·`coa.{SIDE}.jsonl`·`operator.jsonl` 바이트 동일(통합 테스트).
- 감사 정합: `held` 59 == 종결(만료) 59 == 라우팅 `approval_held` 합 59, `cg replay approval` OK.

**검증 (실측)**
| 항목 | 값 |
|---|---|
| `uv run pytest` | **506 passed** (기존 454 + 신규 52) |
| ruff / format | 오류 0 / 변경 0 |
| `mypy --strict src` | 오류 0 (59 files) |
| `lint-imports` | 계약 6 kept |
| `verify_spec.py` | 21 checks passed (계약 22 modules, 런타임 29 modules — `harness/approval.py` 등재) |
| 웹 | `web/` 변경 **0줄** — 이 환경에 Node.js가 없어 `npm run typecheck`·`test`는 실행하지 못했다 |
| 코어 | `src/commandgrid/core/` **0줄**, `golden/*` 불변, `test_legacy_seats.py` 통과 |

**판단·주의**
- **기본값을 `enabled=false`로 두었다.** 설계 DQ-10의 "기본 A-2"는 **켜져 있을 때의 정책**으로
  구현했고, 게이트 자체는 매치·번들 설정으로 켠다. 이유는 실측이다: A-2를 기본으로 켜면 위 표처럼
  룰봇 기준선과 레거시 대조군의 수락 수·상태 해시가 바뀌고, 오퍼레이터 없는 해드리스 판에서는 고영향
  항이 그대로 버려진다. 기준선(`golden/*`·`PRE_P4_2`)은 "같은 코드면 같은 결과"의 닻이라 P4-6에서
  뒤집지 않았다. 콘솔(P4-9)의 운영 기본값 전환은 기준선 재측정과 함께 별도 PR로 남긴다.
- **보류 항은 결정의 명령에서 빠진다.** 아직 발행되지 않은 항을 `orders.jsonl`·라우팅에 남기면
  `cg replay credit` 재계산이 저장 바이트와 갈라진다. 보류 수는 `approval_held`로, 실행 항은
  `executed`로 COA 행 `verdict`에 남는다.
- **승인은 HUMAN 발행이지만 잠그지 않는다.** H-2의 잠금은 "오퍼레이터가 조종을 인수했다"는 뜻이고,
  승인은 "AI 계획을 허가했다"는 뜻이다. 두 개입을 같은 부작용으로 묶으면 승인할 때마다 그 부대가
  300틱 동안 AI 지휘에서 떨어진다.
- **`A-1`의 사후 검토 행은 항 단위 트리거만 센다.** COA 수준 사유(예: 에이전트 신고)를 모든 항에
  복제하면 "아무것도 안 한 항"까지 검토 대상으로 부풀려진다.
- **PR 크기**: 신규 모듈 2개(`coa.py`·`approval.py`) + 하네스·서버·CLI·문서 — 코드 약 1,500줄(테스트
  제외)로 N-20의 400줄을 넘는다. COA 스키마·검증·큐·감사·배관이 한 단계(P4-6)를 끝내는 최소 집합이고,
  절반만 넣으면 "기록은 되는데 막지 못하는" 상태가 된다. 분할 제안은 `coa.py`를 P4-6a, 승인 큐를
  P4-6b로 나누는 것(둘 다 같은 테스트 파일을 공유한다).

