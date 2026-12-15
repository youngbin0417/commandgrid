# CommandGrid

100 ms 결정론적 틱으로 육군 작전 단위 전투를 돌리는 **실시간 C2 워게임**이자, 그 위에 룰봇·인간·LLM 지휘관을 교체해 꽂을 수 있는 **모델 비의존 벤치마크**.

| 문서 | 내용 |
|---|---|
| [`SPEC.md`](./SPEC.md) | 제품·전투·프로토콜 계약 (실행 검증된 도메인 코드 포함) |
| [`AGENTS.md`](./AGENTS.md) | 코딩 규칙·검증 규율·로드맵·PR 규칙 |
| [`BALANCE.md`](./BALANCE.md) | 밸런스 계수 변경 기록 (P1-8 게이트 근거·측정값) |
| `design/VERIFICATION.md` | Phase 0 계약 검증 기록 (20/20 통과) |
| `src/commandgrid/` | 실행 코드 — Phase 0 계약이 승격된 코어·시나리오·룰봇 |

## 현재 상태 (Phase 1-A)

- 코어 엔진(`core/`), 시나리오(`scenarios/`), 룰봇(`agents/rulebot.py`) 구현·검증 완료.
- 룰봇 n=20 밸런스 게이트 통과: BLUE 승률 0.50 (`evals/balance.json`).
- 하네스·서버·웹 UI는 다음 단계(Phase 1-B).

```bash
uv sync
uv run pytest                        # 31 tests (unit + determinism + integration)
uv run ruff check . && uv run ruff format --check .
uv run mypy --strict src
uv run lint-imports                  # core 순수성 계약
uv run python scripts/verify_spec.py # SPEC 코드 블록 == src 재검증
uv run python scripts/run_balance_gate.py 20 27000   # P1-8 밸런스 게이트
make check                           # 위 검증 묶음
```
