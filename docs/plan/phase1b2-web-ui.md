# Phase 1-B-2 — 웹 UI + 리플레이 뷰어 (`web/`, `cg replay serve`)

- **목표**: 브라우저에서 룰봇 매치를 관전하고 인간 지휘관이 개입하며(H-1~H-6), 저장된
  `runs/{id}`를 리플레이로 스크러빙한다(SPEC §7). 웹은 상태를 그리기만 한다(N-18).
- **건드릴 파일**: `web/`(신규 TS+Vite+Canvas 2D), `server/app.py`·`server/ws.py`(상태 페이로드
  확장·`/map`·`/config`·정적 서빙), `server/static.py`·`server/map_api.py`·`server/replay_app.py`(신규),
  `harness/replay.py`(`ReplayPlayer`), `cli.py`(`cg replay serve`), `scripts/verify_spec.py`
  (`RUNTIME_MODULES`), `SPEC.md` §7·§9, `AGENTS.md`(web 빌드), `tests/`.
- **테스트**: `web` Vitest(store·command·렌더 스모크), `tests/unit/test_server_stream.py`(페이로드),
  `tests/unit/test_harness_replay_player.py`(해시 재현), `tests/integration/test_server_web.py`
  (`/`·`/map`·`/config`), `tests/integration/test_replay_app.py`(메타·상태·WS·이벤트·명령 로그).
- **검증 명령**: `cd web && npm ci && npm run typecheck && npm run test && npm run build`,
  `make check`, `uv run python scripts/verify_spec.py`, `cg match serve` + `cg replay serve` 실기동 curl.
- **위험**: (1) `web/dist` 산출물 커밋 금지 — `.gitignore` 확인. (2) 창작 금지 — 모든 화면 수치는
  서버 상태에서만. (3) 리플레이 리빌드가 러너와 틱 단위로 달라지면 해시 불일치 → `ReplayPlayer`를
  `verify_replay`와 같은 순서로 두고 테스트로 고정. (4) `core/`·`scenarios/`·`evals/balance.json` 무수정.
