# CommandGrid

100 ms 결정론적 틱으로 육군 작전 단위 전투를 돌리는 **실시간 C2 워게임**이자, 그 위에 룰봇·인간·LLM 지휘관을 교체해 꽂을 수 있는 **모델 비의존 벤치마크**.

| 문서 | 내용 |
|---|---|
| [`SPEC.md`](./SPEC.md) | 제품·전투·프로토콜 계약 (실행 검증된 도메인 코드 포함) |
| [`AGENTS.md`](./AGENTS.md) | 코딩 규칙·검증 규율·로드맵·PR 규칙 |
| [`BALANCE.md`](./BALANCE.md) | 밸런스 계수 변경 기록 (P1-8 게이트 근거·측정값) |
| `design/VERIFICATION.md` | Phase 0 계약 검증 기록 (20/20 통과) |
| `src/commandgrid/` | 실행 코드 — 코어·시나리오·룰봇(1-A) + 하네스·서버·CLI(1-B-1) + LLM 어댑터(Phase 2) |
| `web/` | TypeScript + Canvas 2D 관전·개입 UI (Phase 1-B-2) |
| [`LICENSE`](./LICENSE) | MIT |

## 현재 상태 (Phase 2)

- 코어 엔진(`core/`), 시나리오(`scenarios/`), 룰봇(`agents/rulebot.py`) — Phase 1-A.
- 룰봇 n=20 밸런스 게이트 통과: BLUE 승률 0.50 (`evals/balance.json`).
- **하네스(`harness/`)** — 실시간·가속 틱 클록, cadence·데드라인 스케줄러, 명령 라우팅·인간 잠금,
  예산 추적, `runs/{id}/` 아티팩트, `ReplayPlayer`(스크러빙)·리플레이 해시 검증.
- **서버(`server/`)** — FastAPI REST + WebSocket 스트림(전체 1 Hz·델타 10 Hz·이벤트),
  정적 지도(`/matches/{id}/map`), `web/dist` 정적 서빙, 리플레이 앱(`/replay/*`).
- **웹(`web/`)** — Canvas 2D 전술 지도(지형·MSR·목표·부대·접촉·항공·효과), 지휘 패널에서
  이동/공격/방어/포격/보급/재밍/정찰/철수/사수 명령과 부대 잠금, 매치 컨트롤, 리플레이 타임라인과
  AI 의사결정·이벤트·비용 패널. 프레임워크 없음, 규칙 계산 없음(N-18).
- **LLM 어댑터(`agents/llm.py`)** — `AsyncOpenAI(base_url, api_key)` 하나로 OpenAI·DeepSeek·
  OpenRouter·사내 vLLM·Ollama를 **설정만 바꿔** 꽂는다(D-4). 정적 prefix는 경기 내내 바이트가 같아
  prompt caching이 히트하고, 응답 형식이 깨지면 1회 재요청, 데드라인을 넘기면 그 관측만 버린다
  (엔진은 기다리지 않는다). 토큰·캐시 히트·비용·지연·폐기 수가 `metrics.json`에 남는다.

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

### LLM 지휘관 꽂기 (Phase 2)

모델은 코드가 아니라 설정이 고른다. 키는 `.env`에만 넣고(`.env.example`은 이름만), 아래 중 하나를 쓴다.

```bash
# 1) 선택자 하나로 진영의 사령관·부대장을 바꾼다 (PROVIDER:MODEL[@BASE_URL])
#    PROVIDER는 환경변수 접두사만 고른다: deepseek → CG_DEEPSEEK_BASE_URL / CG_DEEPSEEK_API_KEY
uv run cg match run --config match.toml --blue-agent openai:gpt-4o-mini --red-agent rulebot \
  --speed 1 --pacing-ms 20 --ticks 3000

# 2) 로컬 vLLM·Ollama는 엔드포인트를 직접 준다 (키 없이도 된다)
uv run cg match run --config match.toml --blue-agent ollama:qwen3@http://127.0.0.1:11434/v1 \
  --speed 1 --pacing-ms 20 --ticks 3000

# 3) 역할을 따로: 사령관만 LLM, 부대장은 룰봇
uv run cg match run --config match.toml --blue-commander-agent openai:gpt-4o-mini
```

`match.toml`에 직접 적어도 같다.

```toml
[side.blue]
commander = { adapter = "llm", model = "muse-ember-1.1", base_url_env = "CG_MUSE_BASE_URL" }
battalion = { adapter = "llm", model = "deepseek-chat", base_url_env = "CG_DEEPSEEK_BASE_URL" }
```

- **`--speed 0`(가속)은 LLM과 함께 쓸 수 없다.** 판단 데드라인은 틱 단위라 가속 모드에서는 벽시계에서
  사라지고, 모든 관측이 조용히 타임아웃된다. 실행기가 이를 거부하고 `--speed 1 --pacing-ms 20`을 안내한다.
- 웹/API도 같은 선택자를 쓴다: `POST /matches` 본문에 `"blue_agent": "openai:gpt-4o-mini"`, 가용
  제공자는 `GET /config`의 `agents.provider_ready`(키 값이 아니라 채워졌는지 여부만)로 확인한다.

**한계**: 룰봇 매치는 아직 4천~5천 틱에 전멸로 끝난다(45분 완주는 밸런스 후속 작업).
LLM 어댑터의 검증은 로컬 스텁 모델과의 **연동(T0)**이다 — 실제 모델의 승률·토큰·지연은 아직
측정하지 않았다(`[T2]`, `CG_ALLOW_REAL=1` + 예산 상한 필요). 이 저장소의 수치는 성능 주장이
아니라 **구조 증거**다 — AGENTS §6.
