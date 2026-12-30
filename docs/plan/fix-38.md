# 이슈 #38 수정 — §2 승격 증거의 시즌 바인딩(재실행·시나리오·시드·앵커 변경 무효화)과 암묵 계약 문서 확정 (계획, 2026-12-29)

- **목표**: `docs/design/implicit-contracts.md` §2에 "미정의"로 남아 있던 두 무효화 조건(**시즌 재실행**·**시나리오·시드·앵커 변경**)을 코드로 구현해 §2를 닫고, 문서 전체를 검토 완료 상태로 정리한다.
  - `gate.json`에 **`season_spec_hash`**(`SeasonSpec.as_dict()`의 정규 JSON sha256)와 **`season_result_hash`**(`season.json` 본문 `result_payload(result)`의 정규 JSON sha256)를 기록한다. 벽시계·UUID는 넣지 않는다(SPEC P4-8: 같은 시즌 두 번 실행 시 `gate.json` 바이트·`digest` 동일).
  - `archive.promote`는 승격 전에 `season_dir / "season.json"`을 읽어 현재 `(spec_hash, result_hash)`를 계산하고, 증거의 해시와 **다르거나 증거에 해시가 비어 있거나 `season.json`이 없으면 거부**한다(fail-closed, §3). 이로써 같은 시즌 디렉터리에서 `run`·다른 후보 `gate`·재실행이 `season.json`을 덮어써 옛 `gate.json`과 어긋난 경우를 모두 막는다.
  - 권위 기록은 `season.json`이다(한 디렉터리에 `season.toml`과 `season.real.toml`이 공존할 수 있어 TOML 경로를 추정하지 않는다). `season.toml`만 바꾸고 실행하지 않았다면 `season.json`과 `gate.json`은 여전히 같은 실행을 가리키고, 다시 실행하면 `season.json`이 새 스펙·결과로 바뀌어 옛 `gate.json`이 자동 무효가 된다.
  - CLI `cg opeval promote`는 `gate.json` 위치(`<season>/generations/<candidate>/gate.json`)에서 `season_dir`을 유도해 `promote`에 넘기고, `load_verdict`를 `try` 안으로 옮겨 `digest` 불일치·JSON 파손을 traceback 없이 `승격하지 않았습니다` + exit 1로 처리한다.
- **건드릴 파일**:
  - `src/commandgrid/evals/opeval/season.py`(`canonical_digest`·`result_payload`·`result_hashes`·`stored_result_hashes`, `write_result`가 `result_payload` 재사용 — `season.json` 바이트 불변).
  - `src/commandgrid/evals/opeval/gate.py`(`GateReport`·`GateVerdict` 해시 필드, `body`·`evaluate`·`load_verdict`).
  - `src/commandgrid/evals/opeval/archive.py`(`PromotionEvidence` 프로토콜 해시 필드, `promote` keyword-only `season_dir` 및 바인딩 대조, docstring).
  - `src/commandgrid/cli.py`(`opeval_promote`의 `try` 범위·`season_dir` 전달).
  - 문서: `docs/design/implicit-contracts.md`(초안 해제·§2 구현 반영·`STALE_EVIDENCE_FILES`=`bundle.py` 상수 명시·§5 `#35` 해결 PR 표기·미해결 표 정리·#30 A/B 상태 정정), `SPEC.md`(§8.5.1 규칙에 증거 무효화 한 줄), `AGENTS.md`(최종 갱신 행에 #38 반영 시 필요 최소한만).
  - 테스트: `tests/unit/test_opeval_gate.py`(`_evidence` 헬퍼·`promote` 호출 갱신 + 재현 테스트), `tests/integration/test_opeval_cli.py`(CLI 통과 테스트 `season.json` 바인딩 + stale·변조 거부 CLI 테스트).
- **테스트**:
  1. `evaluate` → `GateReport`/`load_verdict` 왕복으로 `season_spec_hash`·`season_result_hash`가 보존·결정적인지, `stored_result_hashes(write_result(...))`와 같은지.
  2. (재현 §2-1) 게이트 후 같은 시즌 디렉터리에 새 결과로 `season.json`을 덮어쓰면(시즌 재실행) 이전 `verdict`로 `promote`가 `ArchiveError`로 거부하고 포인터가 그대로인지, 새 `season.json`에 맞춘 새 증거는 통과하는지.
  3. (재현 §2-2) 시나리오·진화 시드·held-out 시드·앵커 번들(및 cadence·rung) 변경 결과로 `season.json`을 쓰면 옛 증거가 거부되는지.
  4. (§3 fail-closed) 해시 필드가 빈 옛 증거, `season.json` 삭제·수기 변조·스키마 불일치를 `promote`가 거부하는지.
  5. (CLI) stale `season.json` 및 `digest` 불일치 `gate.json`에 대해 CLI가 exit 1·`승격하지 않았습니다`를 출력하고 traceback/미처리 예외가 없는지.
- **검증 명령**: `uv run pytest tests/unit/test_opeval_gate.py tests/integration/test_opeval_cli.py`, `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy --strict src`, `uv run lint-imports`, `uv run python scripts/verify_spec.py`.
- **위험**:
  - `GateReport.body()`에 두 키가 추가되면 **새로 생성하는** `gate.json`의 `digest` 값은 바뀐다(계약 변경). `season.json` 바이트·`golden/*`·`core/` 해시는 불변이다. 같은 입력끼리의 결정론 테스트는 유지된다.
  - 이미 커밋된 옛 `gate.json`은 해시 필드가 없어 `season_spec_hash == ""`로 읽히고 `promote`가 fail-closed로 거부한다 — 이는 §3("증거 없음 ≠ 통과")에 맞는 **의도된 거부**이며, `cg opeval gate`를 다시 실행하면 새 증거가 생성된다.
  - `promote`의 `season_dir`은 필수 keyword-only로 두어 호출자가 검증 경로를 빠뜨릴 수 없게 한다. 직접 `GateVerdict`를 만들던 단위 테스트는 실제 `season.json`을 쓰는 헬퍼로 갱신해 검증을 약화하지 않는다.
