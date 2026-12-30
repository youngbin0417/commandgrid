# Phase 4 P4-9 — 오퍼레이터 콘솔 (사후 기록 — 계획 문서 보충, #24)

> **사후 기록 명시**: 이 문서는 PR #17 머지(2026-12-16) 당시 AGENTS §10.1 2단계 규칙에 따라
> 미리 작성되지 않았던 계획 문서를, 문서 드리프트 이슈 #24 후속으로 **사후 보충**한 것이다.
> 아래 5항목은 PR #17의 실제 변경 파일·테스트·검증 결과와 SPEC §10 P4-9 행·§12.11 기록을 근거로
> 재구성했다. 당시 계획이 있었다고 소급 주장하지 않는다.

- **목표**: 지휘통제 화면을 **오퍼레이터 콘솔**로 세운다. 사람이 보는 것은 점수가 아니라 **승인할 근거와
  리스크**이고, 개입의 단위는 부대가 아니라 **COA**다(설계 §4.8, SD-9·SD-10). 서버 `state` 계약은
  추가만 하고(`coa`·`approval`·`moe` 블록), `fog` 뷰에서 상대 진영 정보를 새지 않게 하며(I-6),
  `core/`·`golden/*`·레거시 3좌석 해시는 건드리지 않는다. `[approval] enabled` 기본값은 꺼짐으로 유지한다.
- **건드릴 파일**:
  - 서버: `src/commandgrid/server/console_api.py`(신규 — `coa`·`approval`·`moe` 블록·`fog` 격리·결정 감사 행),
    `src/commandgrid/server/moe_api.py`(신규 — `MoeTracker`, MOE 벡터·1초 시계열 상한 120점, 미측정 `None`),
    `src/commandgrid/server/ws.py`(`state`에 세 블록 additive·공급자 없으면 기존 메시지 유지),
    `src/commandgrid/server/replay_app.py`(`/replay/state` 같은 세 블록·`read_only=true`),
    `src/commandgrid/server/app.py`(`GET /matches/{id}/decisions` — `routing.jsonl`+`credit.{SIDE}.jsonl` 조인),
    `src/commandgrid/harness/approval.py`(`ApprovalQueue.side_summary` — 진영별 수치만, 해시·전역 카운터 없음),
    `src/commandgrid/harness/runner.py`(통신 가동률 틱 표본 등 연결).
  - 웹: `web/index.html`, `web/src/console.ts`, `web/src/console_view.ts`, `web/src/{api,hud,main,protocol,render,style}.ts`·`.css`
    (6패널 — ① COP 지도·ROE 제한 구역, ② COA, ③ 승인 큐, ④ 지침·잠금, ⑤ 결정 감사 추적, ⑥ 작전 효과 시계열;
    점수판 제거, 부대 직접 조종은 접이식 레거시 대조군 패널로 이동).
  - 문서·검증 스크립트: `README.md`, `SPEC.md`(§7.3·§7.6·§7.7·§10 P4-9·§12.11), `docs/design/self-evolving-agent-league.md`,
    `scripts/verify_spec.py`(런타임 모듈 2개 등재).
- **테스트**:
  - `tests/unit/test_console_blocks.py`(12건) — `coa`·`approval`·`moe` 블록 생성, `fog` 격리(상대 키·전역 `summary`·`digest` 부재), 시계열 상한·결정론.
  - `tests/integration/test_operator_console.py`(5건) — 매치 기동(A-2·제한 구역) → 보류 → 승인/기각/수정 → WS 반영 →
    `operator.jsonl` 감사 → `verify_approval` OK, `/decisions` 조인, 리플레이 블록 호환.
  - `web/tests/console.test.ts`(22건 추가, 전체 vitest 59건) 외 `dom-contract.test.ts`·`render.test.ts` 갱신 — id 계약·콘솔 모델·렌더 호출.
- **검증 명령**:
  - `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy --strict src`,
    `uv run lint-imports`, `uv run python scripts/verify_spec.py`
  - `cd web && npm run typecheck && npm run test && npm run build` (또는 `make web`)
- **위험**:
  1. **정보 격리 누수(I-6)** — `fog` 뷰에서 상대 COA·승인 카운터·다이제스트가 가려진 채로라도 나가면 안 된다.
     응답 자체에 상대 키를 만들지 않는 방식(부재)으로 막고 테스트로 고정한다. (후속 #31에서 WS 이벤트 경로 누수가 추가로 발견·해결됨.)
  2. **기준선·해시 변화** — `[approval] enabled` 기본값을 켜면 룰봇 기준선·`golden/*`·레거시 3좌석 해시가 바뀐다.
     기본값은 꺼짐으로 두고 콘솔은 매치별 `approval`로만 켠다(운영 기본값 전환은 #22로 분리).
  3. **미측정을 0으로 표기** — 표본이 없거나 심판(`moe.toml`)이 없으면 `readiness`·`mission_success`는 `None`이어야 한다.
  4. **N-20(변경 ≤ 400줄) 초과** — 실제 비테스트·비데이터 추가가 +2,406줄로 N-20을 초과했다(#24 §4). 소급 분할은 하지 않는다.

## 결과·한계 (PR #17 기준)

- pytest **687 passed**, vitest **59 passed**, `ruff`·`mypy --strict src`·`lint-imports`(7 kept)·`verify_spec.py` 통과. `core/` **0줄**, `golden/*` 불변.
- `cg match serve` 로컬 HTTP·WS 기동으로 콘솔 블록·`fog` 격리·`/decisions`를 확인했다.
- **한계**: ① 실행 환경의 브라우저가 샌드박스 `127.0.0.1`에 붙지 못해 **실제 브라우저 픽셀 확인은 미실행**이다.
  ② ④ 지침 패널의 실행 중 정책 변경 엔드포인트는 설계에 없어 만들지 않았다(현재 값 표시·매치 설정으로 안내).
  ③ 승인 게이트 운영 기본값(`A-2` 켜짐)은 여전히 꺼져 있다(#22).
