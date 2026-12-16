# 이슈 #21 수정 — match_id에 세대 포함·시즌 슬러그 충돌 방지 (계획, 2026-12-16)

- **목표**: 교전 `match_id`가 시즌 슬러그를 12자로 자르고 세대를 담지 않아 서로 다른 시즌·세대의 아티팩트가 같은 `runs/opeval/m-…` 경로를 덮어쓰던 것을 막는다(설계 §13.1 O-4). `match_id`에 후보 세대 이름을 넣고, 시즌 슬러그나 세대 이름이 잘릴 때만 `(season, generation)` 해시 접미사를 붙인다. 짧은 이름은 기존처럼 읽히는 형태를 유지한다.
- **건드릴 파일**: `src/commandgrid/evals/opeval/season.py`(`_match_id`·`run_pair`), `tests/unit/test_opeval_season.py`.
- **테스트**: 짧은 시즌·세대는 해시 없이 `m-t-s-g000-e07br10`. 같은 12자 접두의 시즌(`s-2026-12-a` / `s-2026-12-a-real`)·다른 세대·같은 세대의 다른 후보가 서로 다른 id. 긴 이름에서도 `MATCH_ID_PATTERN`(`m-` 뒤 32자)을 만족.
- **검증 명령**: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy --strict src`, `uv run lint-imports`, `uv run python scripts/verify_spec.py`.
- **위험**: 새 교전의 `match_id`가 바뀌므로 과거 아티팩트 경로와 이름이 달라진다(커밋된 `season*.json`의 옛 id는 역사 증거로 그대로 둔다). `runs_root` 레이아웃은 바꾸지 않는다 — id가 겹치지 않으면 경로도 겹치지 않는다. `[T2]` 원본 아티팩트 보존 정책은 코드 변경이 아니라 저장소 보관 규칙이므로 이번 PR에서 제외한다.