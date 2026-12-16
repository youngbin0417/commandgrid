# Phase 4 P4-8 — 작전 평가 · 승격 게이트: 시즌 · MOE · 앵커 · `gate.json` · 롤백 (계획)

- **목표**: 세대를 채택하는 절차를 만든다. 시즌을 돌려 **MOE 벡터**와 **고정 앵커 대비 짝 비교**를
  내고, G-1~G-11로 판정해 `gate.json`을 쓰며, 승격은 포인터 교체·롤백은 포인터 되돌리기다
  (설계 §10.6·§10.7·§11, SD-6·Q-14).
- **브랜치 기준**: PR #15(`feat/p4-7-reflector`)가 `MERGED`이므로 `main`(9ceb4ac)을 fast-forward하고
  `feat/p4-8-opeval-gate`를 만든다.
- **설계서 위치 준수**: §3.1의 `evals/opeval/` 모듈(`season`·`table`·`gate`·`archive`·`moe`·`evolver`)과
  부록 A의 `bundle.toml` v0.3, §11.1의 `season.toml`, 부록 D-2의 `moe.toml`을 그대로 옮긴다.
  번들 로더는 §3.1 그림의 `agents/league/bundle.py`가 아니라 **`evals/opeval/bundle.py`**에 둔다 —
  로더가 하네스 타입(`SideSpec`·`RoutingSpec`·`ApprovalSpec`)으로 변환해야 하는데 `agents/`는
  `harness/`를 import할 수 없다(import-linter 계약). 경계를 깨는 대신 위치를 분석 계층으로 옮기고
  이 문서에 근거를 남긴다.
- **건드릴 파일**:
  - 신규 `src/commandgrid/evals/opeval/{bundle,moe,season,table,gate,archive,evolver,projection}.py`.
  - `src/commandgrid/evals/opeval/__init__.py`(내보내기), `src/commandgrid/cli.py`(`cg opeval`·`cg league` 별칭).
  - 데이터: `opeval/agents/{blue-anvil,anchor-rulebot-strong}/generations/g000/`,
    `opeval/scenarios/{sc-east-coast-01,sc-ridge-defense-01}/moe.toml`,
    `opeval/seasons/{s-2026-12-a,fixture-s}/season.toml`.
  - 문서: `SPEC.md`(§8.5 모듈 표·§8.5.1 OPEVAL 계약·§10 P4-8 행), `README.md`, `AGENTS.md`,
    `docs/design/self-evolving-agent-league.md`(§13 P4-8), `scripts/verify_spec.py`(런타임 모듈 등재).
- **테스트**:
  - `tests/unit/test_opeval_bundle.py` — 부록 A 검증 규칙 전건, `bundle_hash` 결정성, 세대·포인터,
    제안 적용/거부(프롬프트 문구·모르는 키·중복 문장).
  - `tests/unit/test_opeval_moe.py` — 산식·문턱·`None` vs 0·통신 표본.
  - `tests/unit/test_opeval_gate.py` — G-1~G-11 **경계** 단위 테스트(3.0%p·0.95·+20%·CI 겹침·근거 0.95),
    조기 탈락, `truncated` → 승격 금지, 승격 거부·롤백·아카이브 교체.
  - `tests/unit/test_opeval_season.py` — fixture 시즌 **1회전 결정적 재현**(두 번 돌린 산출물 바이트 동일),
    진영 스왑·짝 시드·예산 중단·`season.json` 왕복.
  - `tests/integration/test_opeval_cli.py` — `run → diagnose --apply → gate → promote(거부)` ·
    `promote/rollback` · `provider_mode=real` 게이트 차단.
- **검증 명령**: `uv run pytest` → `ruff check`/`format --check` → `mypy --strict src` → `lint-imports` →
  `python scripts/verify_spec.py`.
- **위험**:
  1. **모의 성공** — fixture(룰봇) 결과를 성과로 읽는 것. 표·게이트가 `provider_mode`·`[T0]`를 항상 쓰고,
     G-6(사다리)·G-11(근거)이 fixture에서 통과하지 않는다는 사실을 그대로 적는다.
  2. **코어 변경** — 금지. `core/` 0줄, `golden/*` 불변, `web/` 0줄.
  3. **결정론** — `gate.json`·`moe.json`·`table.json`에 벽시계 값을 넣지 않는다. `metrics.json`의
     `duration_wall_seconds` 같은 실측 필드는 읽지 않는다.
  4. **측정 불가 값** — 기각·수정 비율과 신용 평균은 `metrics`의 진영 혼합 집계로는 앵커 비교가 안 된다.
     `operator.jsonl`·`credit.{SIDE}.jsonl`에서 진영별로 다시 센다.
  5. **조용한 무동작** — 리플렉터의 키(`deep_urgency`)와 번들 필드(`deep_min_urgency`)가 다르다.
     매핑 표에 없는 키는 거부한다 — "적용했다"고 적고 아무것도 바뀌지 않는 경로를 만들지 않는다.

## 결과 (2026-12-16)

**한 줄**: 시즌을 돌려 MOE 벡터와 고정 앵커 짝 비교를 내고, G-1~G-11로 판정해 `gate.json`을 쓰며,
승격·롤백이 포인터만 옮기는 작전 평가 계층이 들어왔다. 같은 fixture 시즌을 두 번 돌리면 `gate.json`·
`moe.json`·`table.json`이 바이트로 같다. `core/` 0줄, `golden/*` 불변, `web/` 0줄.

**계약**
- **번들**(부록 A): `id`·`generation`·`adapter`(rulebot|llm)·`[prompt]`·`[[seat]]`(정확히 1개, `per="side"`)·
  `[coa]`·`[approval]`·`[fallback]`·`[legacy]`·`[tier.*]`·`[routing]`. 검증 13규칙(티어 중복·타임아웃 ≤
  좌석 데드라인·모델 이름 선언·cadence ≥ 10·`deadline ≤ cadence x 100`·`max_orders ≤ 12`·프롬프트 상한·
  플레이북 절·기억 상한·승인 트리거·금지 문자열). `bundle_hash` = 매니페스트+교리+기억의 blake2b 16자.
- **MOE**(§11.3): `objective_attainment`(점수 정규화)·`force_preservation`(전력 비)·`readiness`(보급·통신
  가동률 평균)·`rationale_coverage`(COA 근거)·`mission_success`(세 문턱). `None`은 미측정, 0은 측정된 0.
- **시즌**(§11.1): `[[entrant]]` 1개 + `[[anchor]]` N개, `seeds`/`holdout` 분리, `swap`, `ticks`,
  `max_usd`, `prompt_cap_tokens`(낮출 수만), `provider_mode`, `[gate] rungs`.
- **게이트**(§10.6): G-1 구조 · G-2 −3.0%p · G-3 0.95 · G-4 +20% · G-5 held-out · G-6 `5→15→20` ·
  G-7 CI/비용 · G-8 초과 0 · G-9 카탈로그 1종 · G-10 +10%p(플래그) · G-11 0.95·0건.
  `truncated` 또는 실패 1개면 `promotable=false`.
- **승격·롤백**(§10.7): `pointer.json`(이력 포함)·`releases.md` 한 줄. `promote`는 `gate.json`의
  `promotable`을 요구하고, `rollback`은 포인터만 되돌린다.

**실측(T0, fixture 시즌 `fixture-s` — 400틱·2시드·2진영·1앵커)**
- 8교전. `gate.json` 결과: 통과 G-1·G-2·G-3·G-5·G-8·G-9, 해당 없음 G-4(기준선 없음)·G-7(CI 겹침+기준선
  없음)·G-10(승인 꺼짐), 실패 G-6(사다리 `[2]` < 계약 `[5,15,20]`)·G-11(룰봇 COA는 근거가 없다 →
  coverage 0). **`promotable=false`** — fixture가 승격을 만들지 않는다는 증거다.
- 같은 입력 두 번: `season.json`·`table.json`·`table.md`·`moe.json`·`gate.json` **바이트 동일**.
- `diagnose --apply`: 대표 트레이스 1건에서 제안 1건(M-4 `threshold_shift`) → 후보 `g001-cand-1`
  (`deep_min_urgency 3→4`), 프롬프트 문구 교체 제안은 **거부**(조립기가 아직 읽지 않는다).
- `promote`: 게이트 미통과 후보를 **거부**(포인터 파일이 생기지 않는다). 통과 판정으로는 승격 →
  `pointer.json`(history 1) → `rollback --to g000` → history 2줄, 세대 파일은 그대로 남는다.

**한계**
- 실제 모델 시즌(`provider_mode="real"`, `CG_ALLOW_REAL=1`+`CG_MAX_USD`)은 **아직 돌리지 않았다** —
  P4-10 `[T2]`의 몫이다. 계획 시즌 `s-2026-12-a`(6,000틱·시드 7-26/27-46·rung 5→15·$10)는 파일로만 있다.
- 플레이북·기억은 **로드·상한 검증·지문·세대 관리**까지다. 프롬프트 조립기(`agents/llm.py`)는 아직
  이 절을 읽지 않는다(I-3의 prefix 동결 계약을 건드리지 않기 위해) — 후보가 교리 문장만 바꾸면
  실행 거동이 같을 수 있고, 그래서 G-6·G-11이 아니더라도 "행동 지문" 비교는 P4-10의 몫으로 남긴다.
- `[routing]`·`[approval]`은 교전 단위 설정이라 **참가자 번들**이 소유한다(하네스 계약). 앵커는 같은
  정책에서 돈다 — 앵커의 `[routing] enabled=false`는 참가자 교전에 적용되지 않는다.
