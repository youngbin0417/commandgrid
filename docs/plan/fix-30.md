# fix-30 — 고정 앵커 기계적 동결 (이슈 #30, A 범위)

## 범위

이슈 #30의 요구 A(시즌 안 기계적 동결)만 이번 PR에 넣는다. 요구 B(시즌 간 앵커 승계·업그레이드
기록)는 별도 이슈로 남긴다 — 앵커 세대 이력·포인터·기준선 이동 기록은 앵커를 **바꾸는** 결정의
규칙이라, 동결과 한 PR에 묶으면 "동결"과 "승계"가 섞인다.

## 요구 A → 구현

| 요구 | 구현 |
|---|---|
| A-1 시즌 시작 시 앵커 `bundle_hash` 핀 | `SeasonRunner.anchor_pins()` — 라벨 → `bundle_hash`. 한 번 계산하면 다시 계산하지 않는다. `SeasonResult.anchor_pins` → `season.json` |
| A-2 교전 행에 앵커·후보 해시 기록 | `EngagementRow.anchor_bundle_hash` · `entrant_bundle_hash` (`as_dict`·`load_rows` 포함) |
| A-3 게이트 검사 | 신규 게이트 **G-13 앵커 동결** — 모든 교전의 앵커 해시 == 시즌 핀. 불일치·핀 누락·기록 누락은 fail |

추가로 `run_one`이 핀과 다른 앵커 번들을 만나면 `SeasonError`로 멈춘다 — 시즌 도중 앵커 파일이
바뀌면 교전을 **기록하지 않는다**(조용히 새 기준선으로 판정하지 않는다).

## 게이트 ID 선택

신규 게이트 **G-13**으로 둔다(사용자 선택, 1번). G-9(카탈로그 동일)는 `ontology_hash`의 의미라
앵커 번들 해시를 섞지 않는다. #19가 G-12를 새로 추가한 선례와 같다.

`GATE_IDS`·`GATE_NAMES`·`evaluate`·모듈 docstring·CLI 도움말·`SPEC.md`·설계 §10.6·`README.md`·
`tests/integration/test_opeval_cli.py`의 게이트 집합을 같이 고친다.

`early_elimination`에는 넣지 않는다 — 핀 불일치는 `run_one`이 이미 교전 전에 막으므로 남은 rung에
예산을 쓸 이유가 없다.

## 하지 않는 것

- 앵커 세대 이력·포인터, 승계 규칙 문서, 기준선 이동 기록, 겹침 시즌(요구 B) — 별도 이슈.
- 기존 `season.json`·`gate.json` 아티팩트 재생성 — `load_rows`는 해시가 없으면 빈 문자열로 읽고,
  G-13이 그 사실을 fail로 드러낸다(값 없는 통과를 쓰지 않는다).

## 검증

`uv run --frozen pytest -q` · `ruff check .` · `ruff format --check .` · `mypy --strict src` ·
`lint-imports` · `python scripts/verify_spec.py`.
