# CommandGrid

100 ms 결정론적 틱으로 육군 작전 단위 전투를 돌리는 **실시간 C2 워게임**이자, 그 위에 룰봇·인간·LLM 지휘관을 교체해 꽂을 수 있는 **모델 비의존 벤치마크**.

| 문서 | 내용 |
|---|---|
| [`SPEC.md`](./SPEC.md) | 제품·전투·프로토콜 계약 (실행 검증된 도메인 코드 포함) |
| [`AGENTS.md`](./AGENTS.md) | 코딩 규칙·검증 규율·로드맵·PR 규칙 |
| [`BALANCE.md`](./BALANCE.md) | 밸런스 계수 변경 기록 (P1-8 게이트 근거·측정값) |
| `design/VERIFICATION.md` | Phase 0 계약 검증 기록 (20/20 통과) |
| `src/commandgrid/` | 실행 코드 — 코어·시나리오·룰봇(Phase 1-A) + 하네스·서버·CLI(Phase 1-B-1) |
| [`LICENSE`](./LICENSE) | MIT |

## 현재 상태 (Phase 1-B-1)

- 코어 엔진(`core/`), 시나리오(`scenarios/`), 룰봇(`agents/rulebot.py`) 구현·검증 완료 — Phase 1-A.
- 룰봇 n=20 밸런스 게이트 통과: BLUE 승률 0.50 (`evals/balance.json`).
- **하네스(`harness/`)**: 실시간·가속 틱 클록, cadence·데드라인 스케줄러(inline/threaded),
  명령 라우팅·인간 잠금·전달 지연, 예산 추적(기본 무제한 + 기록), `runs/{id}/` 아티팩트, 리플레이 검증.
- **서버(`server/`)**: FastAPI REST(매치 생성·시작·일시정지·배속·종료·인간 명령·오버라이드·스냅샷·아티팩트)
  + WebSocket 스트림(전체 상태 1 Hz, 델타 10 Hz, 이벤트).
- **CLI(`cli.py`)**: `cg match new/run/serve`, `cg replay verify`, `cg report`.
- 웹 UI(`web/`)는 Phase 1-B-2다. 지금은 서버 API와 리플레이 아티팩트로 확인한다.

```bash
uv sync
uv run pytest                        # 91 tests (unit + determinism + integration)
uv run ruff check . && uv run ruff format --check .
uv run mypy --strict src
uv run lint-imports                  # 계층 경계 계약 4개
uv run python scripts/verify_spec.py # SPEC 계약 코드 == src, 런타임 계층 등재 확인

# 헤드리스 매치 1판 → runs/{match_id}/
cat > match.toml <<'TOML'
[match]
scenario = "sc-east-coast-01"
seed = 7
record = true
speed = 0

[side.blue]
battalion = { adapter = "rulebot", cadence_ticks = 30 }

[side.red]
battalion = { adapter = "rulebot", cadence_ticks = 30 }
TOML
uv run cg match run --config match.toml
uv run cg replay verify runs/m-s7-east-coast-01

# 서버 (매치는 POST /matches로 만든다)
uv run cg match serve --config match.toml
curl -s localhost:8080/healthz
curl -s -X POST localhost:8080/matches -H 'content-type: application/json' \
  -d '{"seed": 7, "pacing_ms": 1}' | head

uv run python scripts/run_balance_gate.py 20 27000   # P1-8 밸런스 게이트
make check                           # lint + typecheck + test
```

**한계**: 룰봇 매치는 아직 4천~5천 틱에 전멸로 끝난다(45분 완주는 밸런스 후속 작업).
이 저장소의 수치는 LLM 성능이 아니라 **구조(T0) 증거**다 — AGENTS §6.
