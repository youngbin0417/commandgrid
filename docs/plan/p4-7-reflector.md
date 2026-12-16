# Phase 4 P4-7 — 리플렉터: 실패 분류 · 개선 제안 · 섹션 상한 (계획)

- **목표**: 진영별 투영 아티팩트만 읽어 **결정론적으로 실패를 분류**하고(설계 §10.3 표),
  분류를 겨냥한 **개선 제안**을 상한 안에서만 낸다(§10.4·§10.5). 상한을 넘으면 제안을 만들지 않고
  `None`이다. 번들은 고치지 않는다 — 산출물은 `proposals.jsonl`이고 적용·게이트는 P4-8이다.
- **브랜치 기준**: PR #14가 `MERGED`이므로 `main`(50cbcac)을 fast-forward하고
  `feat/p4-7-reflector`를 만든다.
- **숫자 메모(브리프 대조)**: 브리프·SPEC §10 P4-7 행은 "분류 16종 · 제안 13종"이라고 적었지만,
  설계서 §10.3 표는 **17행**(13 + v0.2 `credit_negative_cluster` + v0.3 `operator_reject_repeat`·
  `approval_stale`·`rationale_unverified`), §10.4 변이 연산 표는 **17행**(M-1~M-11 + R-1~R-6)이다.
  브리프도 "설계서를 끝까지 읽고 그대로 구현하라"고 했으므로 **표를 그대로 구현**하고(누락 없음),
  문서의 숫자를 표 행 수로 정정한다(PR 본문 "SPEC과 다른 점").
- **건드릴 파일**:
  - 신규 `src/commandgrid/evals/opeval/reflector.py` — 투영 로더(경로 화이트리스트), 분류 17종,
    제안 17종(상한·허용 범위 강제), `proposals.jsonl`, 반영 다이제스트.
  - 신규 `src/commandgrid/evals/opeval/__init__.py`.
  - `scripts/verify_spec.py`(런타임 모듈 등재), `SPEC.md`(§10 P4-7 행·§8.6 지표 등재),
    `docs/design/self-evolving-agent-league.md`(§13 P4-7 행), `README.md`(지휘·조작 주체 분리 —
    사용자 요청), `AGENTS.md`(현재 단계).
  - `pyproject.toml` — import 계약 1개 추가: `evals.opeval.reflector`의 분류기는 **순수**해야 한다
    (`time`·`random`·`os`·`secrets`·`asyncio`·`socket`·`httpx`·`openai`·`commandgrid.server` 금지).
- **테스트**:
  - `tests/unit/test_opeval_reflector.py` — 합성 트레이스로 17종 각 1건 · 오탐 0(정상 트레이스에서
    분류 0건) · 제안 17종 각 1건 · 섹션/파라미터 상한 초과 시 `None` · `approval_stale`·기각 사유
    분류 · 진영별 투영 격리(경로 화이트리스트가 전체 `orders.jsonl`·상대 투영을 거부) · 같은 입력
    두 번 → 같은 다이제스트 · 신용 근거(하위 결정 5건).
- **검증 명령**: `uv run pytest` → `uv run ruff check .` → `uv run ruff format --check .` →
  `uv run mypy --strict src` → `uv run lint-imports` → `uv run python scripts/verify_spec.py`.
- **위험**:
  1. **상한을 넘긴 제안이 조용히 통과하는 것** — 모든 연산이 스스로 상한을 검사하고 `None`을
     돌려준다. 프롬프트 상한은 `harness/prompt_budget.SECTION_CAPS`·`PROMPT_CAP_TOKENS`를 그대로
     재사용한다(상한을 복제해 두 곳이 갈라지지 않게).
  2. **진영 밖 데이터 누수**(I-6) — 로더가 요청할 수 있는 이름은 화이트리스트뿐이고, 공유 파일
     (`routing.jsonl`·`operator.jsonl`)은 행의 `side`로 걸러 넣는다. 테스트가 요청 이름을 기록해
     상대 진영 파일을 **한 번도 열지 않았음**을 확인한다.
  3. **비결정론** — 집합 순회 금지, 모든 그룹은 정렬, 평균은 정수 나눗셈, σ는 `math.isqrt`.
  4. **`core/` 0줄 · `golden/*` 불변 · `web/` 0줄** — 리플렉터는 `evals/`에만 있다.

## 결과 (2026-12-16)

**한 줄**: 진영별 투영 아티팩트만 읽어 **실패 17종을 결정론으로 분류**하고, 그 실패를 겨냥한
**개선 제안 17종**을 섹션 상한·파라미터 범위 안에서만 내는 리플렉터가 들어왔다. 상한을 넘는 연산은
제안을 만들지 않고 `None`이다. `core/` 0줄, `golden/*` 불변, `web/` 0줄.

**계약**
- **입력(I-6)**: `RunTraceSource(root, side)`가 허용 이름을 `credit.{SIDE}`·`coa.{SIDE}`·
  `orders.{SIDE}`·`events.{SIDE}`·`routing.jsonl`·`operator.jsonl`로 고정하고, 그 밖은
  `IsolationError`. 공유 파일은 행의 `side`로 걸러 넣는다. `metrics.json`은 두 진영 집계가 섞여
  있어 **읽지 않고** `credit.{SIDE}` 행에서 다시 센다(원자료가 진영별이면 누수가 없다).
- **분류 17종**(§10.3 표 전 행): `timeout_deadline`·`timeout_adapter`·`schema_drop`·
  `reject_out_of_range`·`reject_wrong_platform`·`reject_comm_severed`·`human_lock_clash`·
  `duplicate_fire`·`idle_no_orders`·`intent_drift`·`msr_neglect`·`air_waste`·`tier_mismatch`·
  `credit_negative_cluster`·`operator_reject_repeat`·`approval_stale`·`rationale_unverified`.
  판정은 정수 임계값 비교이고 순서·근거가 고정된다.
- **제안 17종**(§10.4 표 전 행): M-1~M-11 + R-1~R-6. `operator` 문자열은 `"R-1.playbook_patch"` 꼴,
  `evidence`에 표본 수·신용 하위 5건·seeds를 싣는다(§9.7). 같은 절·같은 문장은 한 번만.
- **상한**: `harness/prompt_budget.SECTION_CAPS`·`PROMPT_CAP_TOKENS` 재사용 + 절당 2패치·세대당
  3패치(한 반영 안에서도 누적)·절 성장 +20%(최소 48토큰)·티어 2·출력 200·`max_orders` 6..12·
  cadence 30/50/75·승인 정책 A-0/A-1/A-2·타임아웃 1..1200. 초과 시 `None`.

**실측 (T0)**
| 실행 | 값 |
|---|---|
| 신규 테스트 | **92 passed** (`tests/unit/test_opeval_reflector.py`) |
| 분류 커버리지 | 17/17 픽스처 · 정상 트레이스 오탐 **0** |
| 연산 커버리지 | 17/17 (전제 만족 픽스처에서 제안 확인) |
| 상한 `None` | 절 240 · 절당 2패치 · 세대당 3패치 · SYSTEM 750 · 티어 2 · 출력 250 · `max_orders` 12 · cadence 30 · `prior_recalibrated` · `schema_retry_used` |

**실제 아티팩트 1건**(`runs/m-s7-east-coast-01`, 룰봇 seed 7): BLUE 결정 36·COA 22·라우팅 36 →
`idle_no_orders` 1건 → `M-6.intent_anchor`·`M-10.max_orders_tune` 2건. RED 결정 36·COA 23 →
같은 2건. 요청 파일은 6개뿐이고 상대 진영 파일은 한 번도 열지 않았다. `orders.{SIDE}`·
`events.{SIDE}` 투영은 아직 생산자가 없어 빈 입력으로 들어간다(그 두 파일이 필요한
`msr_neglect`·`air_waste`는 이 판에서 판정 불가 — 남은 일).

**검증 (실측)**
| 항목 | 값 |
|---|---|
| `uv run pytest` | **598 passed** (기존 506 + 신규 92) |
| ruff / format | 오류 0 / 변경 0 |
| `mypy --strict src` | 오류 0 (61 files) |
| `lint-imports` | 계약 **7** kept (리플렉터 결정론 계약 추가) |
| `verify_spec.py` | 21 checks passed (런타임 30 modules — `evals/opeval/reflector.py` 등재) |
| 웹 | `web/` 변경 **0줄**(이 환경에 Node.js 없음 — 실행하지 않음) |
| 코어 | `src/commandgrid/core/` **0줄**, `golden/*` 불변 |

**판단·주의**
- **숫자 정정**: 브리프·SPEC의 "분류 16종 · 제안 13종"은 설계 §10.3/§10.4 표 행 수(17·17)와 다르다.
  브리프가 "표를 그대로 구현"을 요구했으므로 표를 따랐고, SPEC·설계서의 P4-7 행을 17·17로 고쳤다.
- **절 귀속은 추론이다**: `credit.{SIDE}` 행에는 플레이북 절이 없다. 신용 음수 군집은 그 결정이 낸
  명령 종류의 다수결로, 기각 반복은 **기각된 그 항**의 명령 종류로 절을 정한다. 새 아티팩트 필드를
  만들지 않았고(코어·하네스 0줄), 판정 근거 문장에 이 규칙을 적었다.
- **`intent_ref` 미기재**는 `intent.priorities`가 비었고 `obj`·`msr` 종류 근거도 없는 COA로 정의했다
  (봉투에 "무엇을 위한 판단인가"가 없는 상태).
- **`air_waste`의 SEAD**는 손실 300틱 전의 재밍·제압사격 명령이다. 엔진에 별도 SEAD 명령이 없다.
- **기본 컨텍스트는 실측값이 아니라 설계값**이다(`BundleContext` 기본: SYSTEM 676·PLAYBOOK 120 등).
  번들 로더(P4-8)가 이 값을 채우면 상한 검사가 실제 세대 상태로 돈다.
