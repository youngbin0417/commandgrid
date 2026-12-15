# Phase 2 — OpenAI 호환 LLM 어댑터 (계획, 2026-12-15)

**목표**: OpenAI 호환 `chat/completions`(`AsyncOpenAI`, `base_url`/`api_key`/`model` 교체)를
`AsyncAgentAdapter`로 꽂아 룰봇 vs LLM, LLM vs LLM 매치가 CLI·서버에서 설정만으로 완주된다.
LLM이 느리거나 형식을 어겨도 엔진은 기다리지 않고, 실패는 지표로 남는다 (D-4·D-5·D-7·N-19).

**건드릴 파일**
- `src/commandgrid/agents/llm.py` (신규 — prefix·어댑터·JSON 복구·사용량)
- `src/commandgrid/core/agents.py` (`BudgetUsage`에 캐시 토큰·지연·폐기·재시도 계상 추가)
- `src/commandgrid/harness/{scheduler,budget,runner}.py` (타임아웃 판정, 사용량 전달, 어댑터 선택자·메트릭)
- `src/commandgrid/cli.py` (`--blue-agent`/`--red-agent`, 역할별 오버라이드)
- `src/commandgrid/server/app.py` (`POST /matches` 어댑터 선택, `/config` 제공자 가용성)
- `pyproject.toml`·`uv.lock` (`openai`), `Makefile` 삭제 + 문서 명령 통일
- `SPEC.md` §4.10·§6.8·§9·§10·§12, `AGENTS.md`, `README.md`, `.env.example`

**테스트**
- `tests/unit/test_llm_adapter.py` — 로컬 스텁 HTTP 서버로 실제 `AsyncOpenAI` 왕복:
  JSON→Order 파싱, prefix 바이트 고정, `cached_tokens` 집계, 스키마 위반 1회 재요청,
  두 번째 실패 시 폐기 계상, 타임아웃, 코드펜스/부분 JSON 복구
- `tests/unit/test_harness_scheduler.py` — `TimeoutError` → `TIMEOUT` 계상
- `tests/unit/test_agent_selector.py` — `rulebot`/`provider:model`/`@base_url` 선택자와 env 해석
- `tests/integration/test_llm_match.py` — 스텁 서버 상대 LLM 포함 매치 완주·아티팩트·지표

**검증 명령**
```bash
uv run pytest && uv run ruff check . && uv run ruff format --check . \
  && uv run mypy --strict src && uv run lint-imports \
  && uv run python scripts/verify_spec.py
cd web && npm ci && npm run typecheck && npm run test
```

**위험**
- LLM을 `inline` 모드로 돌리면 틱이 막힌다 → LLM 슬롯이 있으면 스케줄러를 `threaded`로 강제.
- prefix에 동적 값이 섞이면 캐시 히트가 사라진다 → prefix는 `static_context_id`·역할·진영으로만 캐시.
- 실측(T2)은 이 PR에 없다. 스텁 서버 증거는 연동(T0)일 뿐 성능이 아니다 (§6.3).
