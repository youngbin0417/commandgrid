# CommandGrid

100 ms 결정론적 틱으로 육군 작전 단위 전투를 돌리는 **실시간 C2 워게임**이자, 그 위에 룰봇·인간·LLM 지휘관을 교체해 꽂을 수 있는 **모델 비의존 벤치마크**.

| 문서 | 내용 |
|---|---|
| [`SPEC.md`](./SPEC.md) | 제품·전투·프로토콜 계약 (실행 검증된 도메인 코드 포함) |
| [`AGENTS.md`](./AGENTS.md) | 코딩 규칙·검증 규율·로드맵·PR 규칙 |
| [`BALANCE.md`](./BALANCE.md) | 밸런스 계수 변경 기록 (P1-8 게이트 근거·측정값) |
| `design/VERIFICATION.md` | Phase 0 계약 검증 기록 (20/20 통과) |
| `src/commandgrid/` | 실행 코드 — 코어·시나리오·룰봇(1-A) + 하네스·서버·CLI(1-B-1) |
| `web/` | TypeScript + Canvas 2D 관전·개입 UI (Phase 1-B-2) |
| [`LICENSE`](./LICENSE) | MIT |

## 현재 상태 (Phase 1-B-2)

- 코어 엔진(`core/`), 시나리오(`scenarios/`), 룰봇(`agents/rulebot.py`) — Phase 1-A.
- 룰봇 n=20 밸런스 게이트 통과: BLUE 승률 0.50 (`evals/balance.json`).
- **하네스(`harness/`)** — 실시간·가속 틱 클록, cadence·데드라인 스케줄러, 명령 라우팅·인간 잠금,
  예산 추적, `runs/{id}/` 아티팩트, `ReplayPlayer`(스크러빙)·리플레이 해시 검증.
- **서버(`server/`)** — FastAPI REST + WebSocket 스트림(전체 1 Hz·델타 10 Hz·이벤트),
  정적 지도(`/matches/{id}/map`), `web/dist` 정적 서빙, 리플레이 앱(`/replay/*`).
- **웹(`web/`)** — Canvas 2D 전술 지도(지형·MSR·목표·부대·접촉·항공·효과), 지휘 패널에서
  이동/공격/방어/포격/보급/재밍/정찰/철수/사수 명령과 부대 잠금, 매치 컨트롤, 리플레이 타임라인과
  AI 의사결정·이벤트·비용 패널. 프레임워크 없음, 규칙 계산 없음(N-18).

```bash
uv sync
uv run pytest                        # Python (unit + determinism + integration)
uv run ruff check . && uv run ruff format --check .
uv run mypy --strict src
uv run lint-imports                  # 계층 경계 계약 4개
uv run python scripts/verify_spec.py # SPEC 계약 코드 == src, 런타임 계층 등재 확인

make web                             # 웹: npm ci → tsc --noEmit → vitest → vite build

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

# 관전·개입: 브라우저에서 http://127.0.0.1:8080/ — 화면에서 새 매치를 만들거나
uv run cg match serve --config match.toml
curl -s localhost:8080/healthz
curl -s -X POST localhost:8080/matches -H 'content-type: application/json' \
  -d '{"seed": 7, "pacing_ms": 100, "speed": 1}'

# 리플레이: 브라우저에서 http://127.0.0.1:8081/
uv run cg replay serve runs/m-s7-east-coast-01 --port 8081

uv run python scripts/run_balance_gate.py 20 27000   # P1-8 밸런스 게이트
make check                           # lint + typecheck + test
```

**한계**: 룰봇 매치는 아직 4천~5천 틱에 전멸로 끝난다(45분 완주는 밸런스 후속 작업).
이 저장소의 수치는 LLM 성능이 아니라 **구조(T0) 증거**다 — AGENTS §6.
