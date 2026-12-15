# Phase 4 P4-1 — bake 핫패스 0: 조회 카운터 0·원문 접근 경계 (계획·결과, 2026-12-16)

- **목표**: P4-0이 세운 bake 계약을 **증거로 고정**한다. ① 조회 경로 21종과 bake 진입점을 계측 래퍼로
  감싼 채 1,000틱·판정 200건·관측 전 경로를 돌려 **조회 카운터 0**을 숫자로 남기고(설계 §5.5),
  ② `world.ontology` 원문 접근을 AST로 모아 **경계 밖 접근을 실패로** 고정한다(설계 §5.4).
  **코어 변경 0** — P4-0~P4-10 사이 코어 변경은 K-1~K-5 밖으로 늘어나지 않는다.
- **결정(2026-12-16, 사용자 확정)**:
  - 설계 §5.2의 `weapon_index`(병종별 주 무기)는 **지금 추가하지 않는다.** 핫패스·어댑터 어디도
    `weapon_for`를 읽지 않아 읽는 곳 없는 테이블이 된다. P4-3 프롬프트 온톨로지 요약에서 필요해지면
    그때 추가한다.
  - 설계 §5.4의 화이트리스트는 **현행에 맞춰 갱신한다.** `core/snapshot.py`(프롬프트 경계로 전달만,
    직렬화 제외)와 `core/orders.py`(`baked`가 없을 때 1회 지연 bake), `harness/`(경계 계층)를 허용
    목록에 넣는다. 원문 참조를 코어에서 제거하는 안은 `build_snapshot`·`llm.py`·`router`를 건드려
    K-1~K-5 밖 코어 변경이 되므로 택하지 않는다.
- **건드릴 파일**: `tests/determinism/test_bake_guard.py`(계측 래퍼·카운터 0·계측기 자기검증),
  `tests/unit/test_ontology_access_boundaries.py`(신규), `SPEC.md` §10 P4-1 행, `AGENTS.md`
  (최종 갱신·현재 단계·N-25 강제 수단), `README.md`(현재 상태).
- **테스트**: `test_hot_path_lookup_counter_is_zero`(1,000틱 + 판정 200건 + 관측 2진영 × 3역할,
  카운터 0), `test_counter_sees_a_real_lookup_and_a_rebake`(계측기가 실제 조회·재-bake를 잡는다 —
  0이 "계측이 꺼져서 0"이 아님을 증명), `test_catalog_original_is_read_only_at_the_boundary`
  (AST — 허용 경로 밖 `.ontology` 접근 0), `test_hot_path_modules_never_read_the_catalog_original`
  (`tick`·`units`·`air`·`comms`·`supply`), `test_detector_sees_the_known_boundary_accesses`
  (탐지기가 실제 코드에서 동작).
- **검증 명령**: `uv run pytest` → `uv run ruff check .` → `uv run ruff format --check .` →
  `uv run mypy --strict src` → `uv run lint-imports` → `uv run python scripts/verify_spec.py`.
- **결과(2026-12-16)**: 336 tests(기존 331 + 신규 5) / ruff 0 / format 0 / mypy 0(48 files) /
  import 5 kept / verify_spec 21 checks. **조회 카운터 0** — 틱 1,000·판정 200건 이상·관측
  40틱 × 2진영 × 3역할 전 경로에서 카탈로그 조회 0회, 재-bake 0회. 계측기 자기검증으로 조회 1회·
  재-bake 1회가 잡히는 것도 확인. `core/` 변경 0줄이라 `golden/*`·`evals/*` 재측정이 없고 해시도 그대로다.
  `web/`은 변경이 없어 `npm run typecheck`·`test`를 돌리지 않았다.
  **환경 주의**: `scripts/verify_spec.py`가 `SPEC.read_text()`를 인코딩 없이 호출해 Windows(cp949 기본)에서
  `UnicodeDecodeError`로 죽는다(P4-1 이전부터 그랬다 — HEAD의 SPEC.md도 같은 위치에서 실패).
  `PYTHONUTF8=1 uv run python scripts/verify_spec.py`로 21 checks 통과를 확인했다. 스크립트 수정은
  P4-1 관심사가 아니라 손대지 않았다.
- **위험**: (1) 계측 테스트가 **봉인 테스트를 대체하지 않는다** — 봉인은 첫 위반에서 즉시 실패해
  깨진 경로를 보여 주고, 계측은 끝까지 돌려 전체 조회 수를 숫자로 남긴다. 둘을 같이 둔다.
  (2) 계측기가 조용히 꺼지면 0이 거짓말이 된다 → 계측기 자기검증 테스트로 막는다(§6.3).
  (3) AST 테스트는 **속성 접근**만 본다 — 카탈로그를 다른 이름으로 받은 뒤 호출하는 경로는
  실행 가드(봉인·계측)가 잡는다. 둘이 서로의 구멍을 덮는다. (4) `core/snapshot.py`·`core/orders.py`를
  화이트리스트에 넣는 순간 "코어가 원문을 읽어도 된다"로 오독될 수 있다 → 허용 사유를 테스트 주석과
  이 문서에 남긴다(전달·지연 bake이며 판정은 `baked`만 읽는다).
