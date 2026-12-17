# 이슈 #20 수정 — R-2 지연 사전 상한과 유효 여유 강제 (계획, 2026-12-17)

- **목표**: ① 리플렉터 R-2 재보정이 실측 p95를 그대로 쓰지 않고 `deadline_ms - safety_ms - min_margin_ms`로 상한 처리한다(라우터가 다음 세대에서 굶지 않게). ② 번들이 **명시한** 지연 사전이 유효 여유를 남기는지 검사해, 후보 생성(`apply_proposals`)과 승격(`archive.promote`)에서 거부한다. ③ `min_margin_ms`의 음수 허용을 없앤다.
- **건드릴 파일**: `src/commandgrid/evals/opeval/reflector.py`(`_op_r2`·`BundleContext.safety_ms`), `src/commandgrid/evals/opeval/bundle.py`(`routing_margin_problems`·`apply_proposals` 가드·`RoutingBlock.min_margin_ms`), `src/commandgrid/evals/opeval/archive.py`(`promote` 가드), `src/commandgrid/harness/tier.py`(`RoutingSpec.min_margin_ms`), `tests/unit/test_opeval_{reflector,bundle,gate}.py`.
- **테스트**: 측정 p95가 데드라인을 넘으면 R-2 제안값이 상한으로 잘리는지. 여유 없는 `prior_p95_ms` 패치와 음수 `min_margin_ms` 패치가 거부되는지, 유효한 패치는 적용되는지. 여유 없는 후보를 승격하지 않는지. 커밋된 `g001-cand-2`가 문제로 잡히는지.
- **검증 명령**: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy --strict src`, `uv run lint-imports`, `uv run python scripts/verify_spec.py`.
- **위험**: 로딩 시점에는 강제하지 않는다 — 커밋된 `g001-cand-2`(P4-10 `[T2]` 증거)는 그대로 로드되어야 재현·감사가 가능하다. 강제는 신규 유입 경로(패치 적용·승격)에만 둔다. 명시하지 않은 티어는 하네스의 보수적 비율이 쓰이는 하네스 정책이므로 검사하지 않는다. `core/`·`golden/*`는 건드리지 않는다.
