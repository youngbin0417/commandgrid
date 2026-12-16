# Phase 4 P4-4 — 모멘트 라우터 · 2티어 `fast`/`deep` · `routing.jsonl` (계획·결과, 2026-12-16)

- **목표**: 매 지휘 관측마다 상태 변화(교전·점령 변화·MSR 단절·손실 급증…)를 **결정론적으로** 접어
  `fast`/`deep` 중 하나를 고르고(설계 §8), 그 결정의 근거·여유·비용을 `runs/{id}/routing.jsonl`에
  한 행씩 남긴다. 라우터는 **순수 함수**(N-22)이고, 신용 행(`credit.{SIDE}.jsonl`)의 `tier`·`late`가
  라우터의 실제 결정을 따라간다.
- **브랜치 기준**: PR #12가 `MERGED`이므로 `main`(2b56895)에서 `feat/p4-4-moment-router`를 만들고
  PR base를 `main`으로 잡았다.
- **건드릴 파일**:
  - 신규 `src/commandgrid/agents/league/router.py`(계약 계층, SPEC §6.9 코드 블록과 바이트 동일) —
    `UrgencyWeights`·`UrgencySignals`·`RouterContext`·`TierPlan`·`plan`·`plan_from_facts`.
  - 신규 `src/commandgrid/agents/league/__init__.py`(패키지 배관).
  - 신규 `src/commandgrid/harness/tier.py` — `RoutingSpec`·`TierSpec`·`TierBinding`·`SeatTierState`,
    티어별 어댑터 조립, 긴급도 신호(스냅샷), 지연 사전, `plan_for`.
  - 신규 `src/commandgrid/harness/routing.py` — `RouteInput`/`RouteRecord`/`RoutingLedger`,
    `routing.jsonl` 본문, 결정 다이제스트, `metrics.routing`(§8.7).
  - 신규 `src/commandgrid/harness/verify.py` — `verify_routing`(조인 무결성),
    `recompute_credit`(`routing.jsonl`로 결정 경계를 되살려 신용을 재계산·바이트 비교, §9.6).
  - 수정 `harness/scheduler.py`(티어 계획 → 어댑터 선택, `Decision.tier/plan`, 좌석 이력),
    `harness/runner.py`(`[routing]`·`[side.*.tiers]` 설정, 티어 어댑터 조립, 라우팅 장부·아티팩트·
    `metrics.routing`·`manifest.routing`, 결정→명령 조인 키), `harness/credit.py`(`tier` 실값·
    `deadline_margin_ms`·`late`), `harness/artifacts.py`(`routing.jsonl`), `harness/__init__.py`,
    `cli.py`(`cg replay routing`·`cg replay credit`), `scripts/verify_spec.py`(런타임 모듈 등재),
    `pyproject.toml`(라우터 순수성 import 계약).
  - 문서 `SPEC.md`(§1.4·§6.9·§7.6·§10 P4-4), `AGENTS.md`(N-22 강제 수단·계약 목록),
    `docs/design/self-evolving-agent-league.md`(§9.6·§13 P4-4 상태), `README.md`, `.env.example`.
- **테스트**:
  - `tests/unit/test_harness_moment_router.py`(15) — 평시 `fast`·모멘트 `deep`·예산 가드·후보 없음·
    `fixed` 대조군·연속 타임아웃·승인 대기·L4·가중치/순서·진동 방지·재현성·타임아웃 상한·금지 import.
  - `tests/unit/test_harness_tier.py`(7) — 긴급도 신호(자기 진영 시야), 세션 이력, 환경변수 이름 규격,
    사전 기본값, 티어 이름 오류.
  - `tests/unit/test_harness_scheduler_tier.py`(5) — **실제로 어느 어댑터가 불렸는가**(deep/fast/예산
    가드/후보 없음/`fixed`).
  - `tests/integration/test_moment_router_match.py`(10) — 행 수 == 결정 수, 두 티어 실사용,
    `routing`↔`orders`↔`credit` 조인, `decision_seq` 단조성, 같은 시드 재현, `fixed:deep` 대조군,
    `no_tier_fits` 무호출+폴백, manifest/metrics 계약, 라우팅 off 하위 호환, 다이제스트가 실측값 무시.
  - `tests/integration/test_routing_verify.py`(5) — 조인 통과, 신용 재계산 일치, 그리고 **깨진 파일을
    잡아내는지**(행 삭제·신용 변조·라우팅 파일 없음).
- **검증 명령**: `uv run pytest` → `uv run ruff check .` → `uv run ruff format --check .` →
  `uv run mypy --strict src` → `uv run lint-imports` → `uv run python scripts/verify_spec.py`.
- **위험**:
  1. **라우팅이 시계에 의존하면 T0가 아니다**(R-14) — 라우터는 순수 함수, 결정 필드는 벽시계와 무관.
     지연·비용은 행에 실리되 **결정 다이제스트에서 제외**한다.
  2. **사전이 보수적이면 `deep`이 영원히 안 뽑힌다** — 기본값(fast 60%·deep 95%)은 첫 경기용이다.
     측정 p95를 `metrics.routing.measured_p95_latency_ms`로 남겨 다음 경기의 `prior_p95_ms`로 넘긴다.
  3. **"항상 deep"으로 수렴**(R-9) — `tier_entropy_milli`·`tier_ratio_milli`·`cost_per_decision`을
     강제로 남기고, 예산 가드는 `deep`을 후보에서 뺀다.
  4. **행에 벽시계를 넣으면 재현이 깨진다** — `credit`은 바이트 동일(지연 없음), `routing`은 결정
     필드 동일(지연은 측정값).
  5. **`no_tier_fits`를 정상 결정으로 세면 가짜 성적** — `SKIPPED`+사유로 강등하고 폴백은 성과 분모에서
     뺀다(§8.5 "함정 하나").

## 결과 (2026-12-16)

**한 줄**: 매 지휘 관측이 긴급도(통신 두절·보급로 손상·목표 상실·근접 접촉·무명령·의도 노후화·직전
기각)와 데드라인 여유·잔여 예산으로 `fast`/`deep`을 고르고, 결정마다 근거·비용·프롬프트 예산을
`routing.jsonl`에 남긴다. 신용 행의 `tier`는 실제 티어(`fast`/`deep`/`none`)이고, `late`는 타임아웃
또는 **음수 여유**(부를 수 없어 포기한 결정)에서 1이다. `core/` 변경 **0줄**, `golden/*` 불변.

**계약**
- **라우터**(`agents/league/router.py`): `RouterContext` → `TierPlan`. 사유 7종(`fast_prior_fits`·
  `deep_urgency`·`escalate_after_timeout`·`budget_guard`·`no_tier_fits`·`prompt_over_cap`·`fixed`).
  긴급도 가중치 3/3/3/2/1/1/1, 임계 `deep_min_urgency=3`, `min_margin_ms=150`, `safety_ms=250`,
  `escalate_after_timeouts=2`(부록 A 기본값). 최근 두 번 `deep`이면 임계−1에서 유지(진동 방지).
- **티어 슬롯**: 좌석마다 `fast`/`deep` 두 어댑터. 모델은 `[side.BLUE.tiers.fast]` 또는 환경변수
  이름 규격 `CG_{SIDE}_{FAST|DEEP}_LLM_{MODEL|BASE_URL|API_KEY}` → 진영 공통 → 전역 순(부록 A, N-13).
  티어 타임아웃은 실효 데드라인을 넘지 않는다. 출력 상한 기본 800.
- **지연 사전**: 경기 시작 동결(I-3). 기본 fast 60%·deep 95% × 데드라인, `prior_p95_ms`로 재보정.
- **예산 가드**: 잔여 비용(µUSD) < `deep` 추정 비용(프롬프트 상한 2,200 in + 티어 출력 상한)이면
  `deep` 제외, 긴급하면 사유를 `budget_guard`로 남긴다.
- **`routing.jsonl`**(§8.6): `(side, seat_id, decision_seq, tick)` 조인 키 + `chosen_tier`·`reason`·
  `deadline_ms`·`prior_p95_ms`·`safety_ms`·`deadline_margin_ms`·`urgency`·`urgency_terms`·`fallback_tier`·
  `escalated`·`policy`·`outcome`·`orders`·`accepted`·`dropped`·`retries`·`adapter_latency_ms`·
  `cost_usd_micro`·토큰·`prompt_budget`·`order_ids`. `chosen_tier="none"`이면 `order_ids`는 비어 있다
  (폴백 명령은 `fallback=true`로 표시되고 `orders.jsonl`에만 있다).
- **`metrics.routing`**(§8.7): `model_tier_used`·`tier_ratio_milli`·`tier_entropy_milli`·`reason`·
  `escalate_rate`·`no_tier_fits[_rate]`·`prompt_over_cap[_rate]`·`deadline_margin_ms` p50/p95·
  `urgency`·`timeout_by_tier`·티어별 비용·`measured_p95_latency_ms`·`saved_vs_fixed_deep`·`by_side`·
  `digest`. 절감은 **두 티어가 모두 측정됐을 때만** 숫자를 낸다(`unavailable`이면 `null`).
- **`manifest.routing`**: 정책·임계·긴급도 가중치·좌석별 사전/타임아웃/출력 상한/티어 모델.
- **검증 CLI**: `cg replay routing <run>`(라우팅·명령·신용 조인), `cg replay credit <run>`
  (`routing.jsonl`로 창을 되살려 `credit.{SIDE}.jsonl`을 **재계산**하고 저장 바이트와 비교 — §9.6이
  "P4-4 이후"로 미뤄 둔 경로).

**실측 (T0, 룰봇 1좌석, `sc-east-coast-01` seed 7, 사전 `fast=300ms`·`deep=900ms`)**

| 실행 | 결과 | 결정 | fast/deep/none | 사유 | 여유 p50/p95 | `escalate_rate` | 엔트로피 | `routing`/`credit` 검증 |
|---|---|---|---|---|---|---|---|---|
| 1,200틱 | RED 승 | 48 | 22/26/0 | `fast_prior_fits` 22 · `deep_urgency` 26 | 850/1450 ms | 0.5417 | 916‰ | OK / OK |
| 4,293틱(전멸 종료) | BLUE 승 | 172 | 30/142/0 | `fast_prior_fits` 30 · `deep_urgency` 142 | 850/1450 ms | 0.8256 | 348‰ | OK / OK |
| 1,200틱 `fixed:deep` 대조군 | RED 승 | 48 | 0/48/0 | `fixed` 48 | 850/850 ms | 1.0 | 0‰ | OK / OK |
| 1,200틱 사전 미달(`fast=1900`·`deep=1950`) | RED 승 | 48 | 0/0/48 | `no_tier_fits` 48 | — | 0.0 | — | OK / OK |

- **재현**: 같은 설정·시드 두 판의 `metrics.routing.digest`와 `credit.{SIDE}.jsonl` 바이트가 같다
  (`test_moment_router_match.py::test_same_seed_reproduces_routing_and_credit`).
- **신용 재계산**: 1,200틱·4,293틱·`no_tier_fits` 판 모두 재계산 결과가 저장 파일과 **바이트 동일**
  (BLUE/RED 24·24, 86·86, 24·24 행). 폴백이 지휘를 이어받은 판까지 맞는다.
- **정직한 계상**: `no_tier_fits` 판은 호출 0·`SKIPPED` 48·폴백 48로 남고, 신용 평균은 −54(부르지
  못한 결정의 `late` 항)다. "타임아웃 0%"가 라우터의 회피로 만들어진 가짜 성적이 되지 않는다.
- **기본값의 의미**: 기본 사전(60%/95%)에서는 `deep` 여유가 −150 ms라 첫 경기는 `fast`만 쓴다(설계
  §8.4 "보수적 기본값"). 위 표는 측정 사전을 넣은 판이다 — `measured_p95_latency_ms`가 다음 경기의
  `prior_p95_ms`가 된다(R-2 recalibrate).

**검증 (실측)**

| 항목 | 값 |
|---|---|
| `uv run pytest` | **454 passed** (기존 412 + 신규 42) |
| ruff / format | 오류 0 / 변경 0 |
| `mypy --strict src` | 오류 0 (56 files) |
| `lint-imports` | 계약 **6 kept** (라우터 순수성 계약 추가) |
| `verify_spec.py` | 21 checks passed (계약 21 모듈, 런타임 28 모듈 등재) |
| 웹 | `web/` 변경 **0줄** (Node.js 없는 환경이라 `npm run typecheck`은 실행하지 않았다 — PR 본문 기재) |
| 코어 | `src/commandgrid/core/` **0줄**, `golden/*` 불변 |

**판단·주의**
- **`late`의 정의를 하나 늘렸다**: `TIMEOUT` 또는 `deadline_margin_ms < 0`. 후자는 "후보가 없어 부르지
  못한 결정"(`no_tier_fits`)에도 걸린다 — 아무것도 안 한 결정은 `late` 항만 받는다는 §9.3 규칙과 맞고,
  라우팅 이전 동작(타임아웃 판정)은 그대로다.
- **`routing.jsonl`은 바이트 동일 계약이 아니다.** 지연·비용은 측정값이라 판마다 다르고, 지연은 다음
  경기의 사전 재보정에 필요하다(§8.4). 계약은 **결정 필드**의 동일성이고 `decisions_digest()`가 그걸
  해시한다. `credit` 행은 반대로 벽시계를 싣지 않아 바이트 동일이다.
- **`deep`을 못 부르는 이유를 숨기지 않는다**: 여유 부족은 `no_tier_fits`, 예산 부족은 `budget_guard`,
  승인 대기는 `fast_prior_fits`(올리지 않음), 상한 초과는 `prompt_over_cap`으로 구분된다.
- **PR 크기**: 신규 4모듈 + 하네스·CLI 연동으로 코드 약 1,060줄(테스트 제외) — N-20의 400줄을 넘는다.
  P4-4 한 단계를 닫는 최소 집합이고(라우터·배관·행·검증), 라우터를 계약 계층에 두는 이상 SPEC 코드
  블록과의 바이트 동일이 필요해 분할 이득이 작다. 다음 단계(P4-6 COA·승인)는 `routing.jsonl`에
  `coa_id`·`approval_*` 필드를 더하는 별도 PR이다.
