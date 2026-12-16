# Phase 4 P4-3 — 프롬프트 하드 상한 2,200·L0~L4 압축 사다리·온톨로지 요약 재작성 (계획·결과, 2026-12-16)

- **목표**: 모델로 나가는 프롬프트를 **2,200 토큰 하드 상한** 아래로 붙잡는다(N-26, I-13, SD-4). 조립할
  때마다 섹션별로 추정하고, 넘으면 **L1d(유닛 행 정적 필드)→L2(접촉·사건)→L3(플레이북·기억 절 삭제)**
  순서로 결정론적으로 자르고, 그래도 넘으면 **호출하지 않는다**(`L4` = `SKIPPED` +
  `reason=prompt_over_cap`). 지금 실측은 east-coast 2,529 · ridge-defense 2,369 토큰으로 **둘 다 상한을
  넘는다** — 온톨로지 요약(344)과 유닛 행·공중 영역 셀 나열이 원인이다(설계 §7.3).
- **건드릴 파일**:
  - 신규 `src/commandgrid/harness/prompt_budget.py` — 토큰 추정(`ceil(utf8_bytes/4)`), 섹션 상한표,
    `assemble()`(L0~L4 사다리), `PromptPlan`, `PromptTelemetry`(metrics 기록).
  - 수정 `core/snapshot.py`(L1a 공중 직사각형 런·L1c `[x,y]` 섹터·L1d 유닛 행 열 지향 인코딩,
    `estimate_tokens`), `core/ontology.py`(`brief()` 재작성 — 344 → ≤165), `core/agents.py`
    (`PreparedPrompt`·`PromptAwareAdapter` 경계), `agents/llm.py`(SYSTEM 압축 787 → ≤750, 섹션 분해
    `prompt_sections`·`static_prefix(drop=)`·`observe(prompt=)`), `harness/scheduler.py`(조립·건너뛰기·
    텔레메트리), `harness/runner.py`(`prompt_cap_tokens` 설정·`metrics.prompt_budget`), `harness/__init__.py`,
    `scripts/verify_spec.py`(런타임 모듈 등재).
  - 문서 `SPEC.md` §3.7·§10 P4-3 행(+ 코드 블록 동기화), `AGENTS.md`(현재 단계·N-26 강제 수단), `README.md`.
- **테스트**: `tests/unit/test_prompt_budget.py`(추정·섹션 상한·L1d/L2/L3 절삭·L4 건너뛰기·결정론),
  `tests/unit/test_prompt_sections.py`(두 시나리오·양 진영·여러 틱 0/500/1,500/3,000에서 **추정 ≤ 2,200**,
  온톨로지 ≤ 165·SYSTEM ≤ 750), `tests/integration/test_prompt_budget_match.py`(상한을 낮춘 매치에서
  `SKIPPED`·`prompt_over_cap`·`metrics.prompt_budget` 계상, 정상 상한에서는 절삭 0).
- **검증 명령**: `uv run pytest` → `uv run ruff check .` → `uv run ruff format --check .` →
  `uv run mypy --strict src` → `uv run lint-imports` → `uv run python scripts/verify_spec.py` →
  `cd web && npm run typecheck && npm run test`.
- **위험**: (1) payload 인코딩을 바꾸면 `digest()`가 바뀐다 — 리플레이 해시(`state_hash`)는 payload를 쓰지
  않으므로 영향 0이지만, payload 문자열을 단언하는 테스트는 **바뀐 계약에 맞춰** 고친다(약화 금지).
  (2) 접촉·사건 절삭이 결정을 흐리게 할 수 있다 — L2는 상한을 넘을 때만 켜고, 잘린 수를
  `prompt_budget.trims`에 남긴다. (3) prefix(캐시 키)를 자르면 캐시가 깨진다 — L3은 섹션 삭제만 하고
  **매치 안에서 한 번 고른 삭제 집합을 그대로 동결**한다(`static_prefix(drop=...)` 캐시 키에 포함).
  (4) `SKIPPED`가 정상 결정으로 세어지면 모의 성공이 된다 — `order_validity` 분자·분모에 넣지 않고
  `metrics.prompt_budget.skipped`로 따로 센다.

## 결과 (2026-12-16)

**한 줄**: 두 시나리오·양 진영·초반부터 후반까지 **실제로 조립한 프롬프트가 1,644~2,113 토큰**으로
하드 상한 2,200 아래에 들어왔다(v0.1: east 2,529 · ridge 2,369 — 둘 다 초과). 넘으면 L1d→L2→L3
순서로 자르고, 다 잘라도 넘으면 **부르지 않는다**(`SKIPPED` + `reason=prompt_over_cap`). 계상은
`metrics.prompt_budget`에 남고, 상한을 300으로 낮춘 매치에서는 **HTTP 요청 0건**·전 관측 `SKIPPED`·
폴백 주문으로 지휘가 이어졌다.

**계약**
- **상한**: `PROMPT_CAP_TOKENS = 2200`(고정). `match.toml [match] prompt_cap_tokens`로 **낮출 수만**
  있다(`ge=1, le=2200`) — 상한을 올려 초과를 통과시키는 설정은 없다(G-1·N-26).
- **섹션**: `system`·`scenario`·`ontology`(+아직 없는 `playbook`·`memory`) + 동적 `snapshot`.
  상한표는 §7.1 그대로(`750/55/165/240/100/890`). prefix는 섹션 사이 `\n\n`, 삭제 집합까지 캐시 키다.
- **사다리**: `L0` as-is → `L1d.unit_rows`(상수 열 → `constant`) → `L2.contacts_12/8` →
  `L2.events_8/4` → `L3.playbook` → `L3.memory` → `L4 SKIPPED`. 각 단계는 실제 조립 바이트로 재고,
  줄지 않으면 기록하지 않는다. 절삭 목록은 `prompt_budget.trims`.
- **L4 계상**: `Decision.status="SKIPPED"`, `error="prompt_over_cap"`, `metrics.prompt_budget.skipped`
  (+`over_cap_rate`). `order_validity` 분자·분모에 넣지 않고, 폴백 좌석은 `by_reason=prompt_over_cap`으로
  결정론 주문을 낸다(§4.11).

**실측 (T0, 캡처한 프롬프트 추정 토큰)**

| 시나리오 | 틱 | BLUE | RED |
|---|---|---|---|
| east-coast | 0 | 1,644 | 1,570 |
| east-coast | 500 | 1,928 | 2,107 |
| east-coast | 1,500 | 2,020 | 1,970 |
| east-coast | 3,000(종료 후 마지막 관측) | 1,722 | 1,970 |
| ridge-defense | 0 | 1,660 | 1,595 |
| ridge-defense | 500 | 1,894 | 1,610 |
| ridge-defense | 1,500 | 2,061 | 2,113 |
| ridge-defense | 3,000 | 2,091 | 1,876 |

섹션 실측: `system` **676**/750 · `scenario` **44**/55 · `ontology` **163**/165 · prefix **883** ·
payload 시작 **761** → 중반 **1,230**.

v0.1 → v0.3 절감: 온톨로지 요약 344 → **163**(−181), SYSTEM 787 → **676**(−111, 문장 압축 L0b),
payload 시작 1,398 → **761**(−637: 공중 50셀 → 사각형 1개 ≈−275, 유닛 열 지향 표 ≈−345, 섹터 `[x,y]` 등).

**브랜치 기준**: 착수 시 PR #10(`feat/p4-2-single-c2-seat`)이 OPEN이라 그 커밋(f8e8610)에서
`feat/p4-3-prompt-budget`을 땄다. 작업 중 PR #10이 **머지**되어(2026-12-15T23:54Z, merge `b3588ee`)
`main`으로 rebase하고 **PR base를 `main`으로** 옮겼다 — 브리프의 두 번째 분기(OPEN이면 p4-2 base)가
그 순간 첫 번째 분기(MERGED면 main base)로 바뀐 것이다. `main`과 `f8e8610`의 트리는 같아 충돌은 없었고,
rebase 뒤 395 테스트를 다시 돌려 통과했다.

**검증 (실측)**
| 항목 | 값 |
|---|---|
| `uv run pytest` | **395 passed** (기존 371 + 신규 24) |
| 신규 테스트 | `tests/unit/test_prompt_budget.py`(15) · `tests/unit/test_prompt_sections.py`(4) · `tests/integration/test_prompt_budget_match.py`(5) |
| 조립 하드 검사 | 스텁 서버가 받은 system+user 바이트를 직접 재서 `max ≤ 2,200` — 기본 상한 매치 120틱 |
| L1d 경로 | `prompt_cap_tokens=1600` 매치 → 첫 요청 payload에 `own_units.constant`가 있고 `posture` 열이 없다 |
| L4 경로 | `prompt_cap_tokens=300` 매치 → **요청 0건**, `skipped == planned`, `over_cap_rate 1.0`, 폴백 `issuer=SYSTEM` 주문 존재 |
| 정적 검사 | ruff 0 / format 0 / mypy 0(51 files) / lint-imports 5 kept / `verify_spec` 21 checks |
| 웹 | **이 환경에 Node.js가 없어 `npm run typecheck`·`npm run test`를 실행하지 못했다.** `web/` 변경 0줄(계약 변경 없음) — PR 본문에 그대로 적는다 |

**판단·주의**
- **SNAPSHOT 섹션 가이드(890)는 중반에 넘는다**(실측 1,045~1,230). v0.3의 "COP ≈ 705 + op" 계산이
  낙관적이었다 — 실제 관측에는 `events`(12건 ≈ 244토큰)와 `intent`(한국어 제약·fallback 문장 ≈ 191토큰)가
  늘 붙는다. 총합 상한(2,200)은 지켜지고, 총합이 상한에 닿으면 L2가 `events`를 8·4건으로 자른다.
  890을 **항상** 강제하면 중반 내내 사건을 4건으로 깎아 정보만 잃는다. 이 초과는
  `metrics.prompt_budget.sections_over_cap`에 그대로 드러나며, 다음 손볼 곳은 payload가 아니라
  `intent` 직렬화(한국어 문장)와 `events` 인코딩이다.
- **L1b(기본값 필드 생략)는 넣지 않았다.** 열 지향 표가 필드 이름 반복을 이미 없앴고, 기본값 열을
  지우면 "전부 IDLE/HOLD"라는 정보가 사라진다. 그 절감은 필요할 때 L1d가 상수 열을 `constant`로 접어
  **정보 손실 없이** 낸다(문서화: `prompt_budget.py` 모듈 docstring).
- **`weapon_index`는 추가하지 않았다.** 설계 §5.2가 P4-3 소비자를 예상했지만, 온톨로지 요약은
  경계(`snapshot.ontology.brief()`)의 순수 파생이고 핫패스가 아니다. baked 테이블에 넣으면
  `bake_hash`·`golden/*`가 바뀌는데 소비자가 없어 근거가 없다 — 소비자가 생길 때 추가한다(SPEC §10 P4-1 행에 반영).
- **어댑터 경계를 하나 늘렸다**: `PromptAwareAdapter`(섹션·prefix·`PreparedPrompt`)와
  `core/agents.PreparedPrompt`. 예산 판정은 하네스가 소유하고(§7.2), 어댑터는 **받은 바이트를 그대로**
  보낸다. 어댑터가 따로 조립하면 "잰 것"과 "보낸 것"이 갈라지므로 이 경계가 N-26의 실제 강제 지점이다.
- **payload 인코딩이 바뀌었으므로**(열 지향 표·`[x,y]`·직사각형 런) `snapshot.digest()`도 바뀐다.
  `state_hash`(리플레이 해시)는 payload를 쓰지 않아 **영향 0**이고, payload 모양을 단언하던 테스트 셋
  (`test_evals_suite`·`test_llm_match`·`test_server_llm`)은 `conftest.first_unit_id()`로 계약에 맞춰 고쳤다
  (단언 약화 아님).
- **`over_cap_actual`(응답 usage 실측)은 아직 없다.** 재시도 시 `tokens_in`이 누적되어 호출 단위 실측이
  아니게 되므로 P4-10 `[T2]` 실측에서 다룬다 — 이번 PR은 `[T0]` 추정·강제까지다.
