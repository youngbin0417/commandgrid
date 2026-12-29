# Phase 4 P4-10 — 실 모델 `[T2]` 시즌 1회전·세대 1회 진화 (사후 기록 — 계획 문서 보충, #24)

> **사후 기록 명시**: 이 문서는 PR #18 머지(2026-12-16) 당시 AGENTS §10.1 2단계 규칙에 따라
> 미리 작성되지 않았던 계획 문서를, 문서 드리프트 이슈 #24 후속으로 **사후 보충**한 것이다.
> 아래 5항목과 결과는 PR #18의 실제 변경·실측 기록과 SPEC §12.12를 근거로 재구성했다.
> **이 실행은 Phase 4의 성능 주장(C-7~C-13)을 증명한 완료 실측이 아니다** — 계약 사다리(`5→15→20`) 미달·승격 0회이며 후속 실측은 #23이 추적한다.

- **목표**: 룰봇 fixture로만 돌던 자가성장 루프(`시즌 1회전 → 리플렉터 진단 → 후보 세대 생성 → 승격 게이트`)를
  실제 모델 응답(`provider_mode = "real"`, `[T2]`)으로 한 번 끝까지 돌려 **도구가 실측에서 막히는 지점**과
  **실측 수치·지출·게이트 판정**을 확보한다. `core/` 0줄·`golden/*` 불변·N-15(모의 성공 금지)를 지키고,
  비용은 `CG_ALLOW_REAL=1` + `CG_MAX_USD` + 단가표 `[budget]` 없이는 시작하지 않게 강제한다.
- **건드릴 파일**:
  - 코드: `src/commandgrid/agents/llm.py`(`LLMSettings.extra_body`·`CG_LLM_EXTRA_BODY` JSON 추가 요청 필드, 계약 필드 덮어쓰기 금지),
    `src/commandgrid/evals/opeval/season.py`(`pacing_ms` 설정·real 기본 `TICK_MS` 100, `[budget]` 단가표 파싱·예산 전파·단가표 없는 real 시즌 거부, 짝 비용 기반 예산 투영),
    `src/commandgrid/evals/opeval/evolver.py`(`candidates=0`이면 제안만 생성, 빈 세대 번호 선택으로 기존 후보 덮어쓰기 방지, I-9),
    `src/commandgrid/cli.py`, `src/commandgrid/harness/runner.py` 연결.
  - 데이터·증거: `opeval/seasons/s-2026-12-a/season.real.toml`, `season.g000.json`·`table.g000.*`·`moe.g000.json`·
    `season.json`·`table.*`·`moe.json`, `generations/g000/{proposals.jsonl,reflections.json}`,
    `generations/g001-cand-2/{gate.json,archive.json}`, `opeval/agents/blue-anvil/generations/g001-cand-2/`, `.env.example`, `README.md`·`SPEC.md`·설계서·해당 디렉터리 `README.md`.
- **테스트**:
  - `tests/unit/test_llm_adapter.py` — `extra_body`가 SDK 요청에 실리는지, `model`·`messages`·`max_tokens`·`response_format`·`seed` 등 계약 필드 덮어쓰기 거부(2건 추가).
  - `tests/unit/test_opeval_season.py` — real 시즌 `pacing_ms` 기본 100·비 100 거부, `[budget]` 단가표 반영·단가표 없는 real 시즌 거부, `candidates=0` 후보 미생성, 빈 세대 번호 선택(시즌 테스트 포함 총 4건 추가).
- **검증 명령**:
  - T0: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy --strict src`, `uv run lint-imports`, `uv run python scripts/verify_spec.py`
  - T2(실측, 비용 발생): `.env` 로드 후 `CG_ALLOW_REAL=1 CG_MAX_USD=3.00`·모델 환경변수·`CG_LLM_EXTRA_BODY`(추론 비활성)를 설정하고
    `uv run cg opeval run --season opeval/seasons/s-2026-12-a/season.real.toml` → `diagnose ... --apply 1` →
    `gate --season ... --bundle blue-anvil --candidate g001-cand-2 --baseline-cost-micro 10974`
    (정확한 명령은 `opeval/seasons/s-2026-12-a/README.md`).
- **위험**:
  1. **예산 폭주·비용 0 계상** — 단가표가 없으면 비용이 0으로 남아 `CG_MAX_USD`를 강제할 수 없다 → 단가표 필수·투영 예산으로 해결.
  2. **데드라인 왜곡** — `pacing_ms=1`이면 2,000 ms 데드라인이 벽시계 20 ms가 되고, 추론을 켠 모델은 2,000 ms를 12/12 초과한다 → `pacing_ms` 강제와 `CG_LLM_EXTRA_BODY` 추론 비활성 조건을 명시한다.
  3. **모의 성공·과대 해석(N-15)** — 5분 실행 창 제약으로 사다리가 `rungs = [1]`(`n = 1`, 4교전)에 머무르고 대조군이 없다. C-7~C-13을 주장하지 않고 한계를 그대로 기록한다.
  4. **게이트 맹점** — `prior_p95_ms.fast=1,797` 재보정이 양 티어를 모두 탈락시켜 후보의 24/24 결정이 `no_tier_fits`·호출 0·폴백만으로 돌아갔고, 당시 게이트는 G-6만 실패했다. `match_id`에 세대가 없어 후보 시즌이 g000 교전 아티팩트를 덮어썼다.

## 결과·후속 (PR #18 및 후속 수정 반영)

- **실측 수치(PR #18 당시 기록, SPEC §12.12)** — `sc-east-coast-01` 600틱(60초)·cadence 50·진화 시드 7·held-out 27·`rungs=[1]`(n=1, 4교전).
  지출 **43,896 µUSD($0.0439)**(상한 $3.00), 추론 비활성 시 호출 평균 1,321 ms·p95 1,541 ms(추론 켜면 12/12 `TIMEOUT`).
  g0 임무 성공 **0.25** vs 앵커 **0.50**, 근거 충실도 **0‰**, 최저 유효율 0.8433(G-3 조기 탈락 사유).
- **게이트·승격** — 후보 `g001-cand-2`(`bundle_hash 4c4eb31e9b162620`)는 호출 0·폴백만으로 당시 G-6만 실패해 **승격 불가(승격 0회)**.
  pytest **693 passed**(신규 6건), `core/` 0줄, `golden/*` 불변.
- **당시 드러난 후속 항목의 현재 상태**:
  - R-2 재보정이 라우터를 굶김 → **해결**(#20, PR #47: 재보정 상한 제한).
  - 호출 0·폴백 후보가 성과 게이트 통과 → **G-12 추가로 해결**(#19, PR #43: 폴백 비율 ≥ 50% 탈락·호출 0은 사람 검토 플래그, 현재 게이트는 **G-1~G-13 13개**).
  - `match_id` 충돌로 g000 교전 아티팩트 덮어씀 → **해결**(#21, PR #45: `match_id`에 세대·후보 구분 포함).
  - 앵커 `bundle_hash` 시즌 핀 부재 → **A 범위 해결**(#30 A, PR #48: G-13 앵커 동결; 시즌 간 앵커 승계 B는 #30에 남음).
  - **미해결(#23)**: 계약 사다리 `5→15→20` 실측(n≥20 포함)·승격 1회 이상·대조군(`fixed:deep`·`legacy3`·상한 off·`coa` on/off) 실행은 아직 없다.
