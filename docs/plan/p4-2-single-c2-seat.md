# Phase 4 P4-2 — 단일 C2 좌석 통합·`fallback.py`·레거시 3좌석 대조군 (계획·결과, 2026-12-16)

- **목표**: 지휘를 **진영당 한 좌석**(`seat_id="{SIDE}:TOC-C2"`, `role="COMMANDER"` 호환)으로 접는다
  (설계 §4.1·N-27). 그 좌석은 COP 전체(`formation_id=None`)를 보고 **11종 명령·`max_orders=12`·
  유효 20틱·cadence 50·데드라인 2,000 ms**를 좌석 스펙으로 덮어쓴다(K-4 경로 재사용). 단일 좌석 =
  단일 장애점이므로 `fallback.py`로 **결정론 기본 태스크**를 두고, 레거시 3좌석은
  `--seat-mode legacy` **옵트인 대조군**으로만 만든다. **코어 변경 0** — `core/`는 한 줄도 고치지 않는다
  (P4-0이 연 `build_snapshot` 오버라이드 경로만 쓴다).
- **건드릴 파일**:
  - 신규 `src/commandgrid/harness/seat.py` — 좌석 정의(`SeatSpec`·`seats_for(mode)`·`C2_*` 상수·
    `scheduled_calls`), `src/commandgrid/harness/fallback.py` — 폴백 주문(순수·결정론).
  - 수정 `harness/scheduler.py`(좌석 `seat_id`·`fallback` 표시·연속 실패 계수·좌석별 호출 계수),
    `harness/runner.py`(`seat_mode` 설정·좌석 기반 슬롯 구성·manifest/metrics 좌석 블록·스냅샷 좌석 스펙),
    `harness/artifacts.py`(리포트 좌석 줄), `agents/rulebot.py`(통합 좌석 분기), `agents/llm.py`(봉투
    `formation_id` = 대상 유닛 제대), `cli.py`(`--seat-mode`), `server/app.py`(`/config` 좌석 모드),
    `harness/__init__.py`, `scripts/verify_spec.py`(런타임 모듈 등재).
  - 문서 `SPEC.md` §10 P4-2 행(+ 코드 블록 동기화), `AGENTS.md`(현재 단계·N-27 강제 수단), `README.md`.
- **테스트**: `tests/unit/test_harness_seat.py`(좌석 정의·호출 수 계약 27,000→540 / 6,000→120·레거시
  기본값), `tests/unit/test_harness_fallback.py`(폴백 주문 결정론·defend/resupply/hold·3연속 임계·
  예산 소진), `tests/integration/test_single_seat_match.py`(1좌석 결정론 2회 동일 해시·manifest 좌석·
  실측 호출 수), `tests/integration/test_legacy_seats.py`(레거시 모드가 **P4-2 이전 해시·명령 수와
  동일**), 통합 테스트 정리(`test_llm_match.py`·`test_server_llm.py`·`test_evals_suite.py`는 레거시
  모드에서 역할 구조를 검증하고, 새 기본값은 별도 케이스로 확인).
- **검증 명령**: `uv run pytest` → `uv run ruff check .` → `uv run ruff format --check .` →
  `uv run mypy --strict src` → `uv run lint-imports` → `uv run python scripts/verify_spec.py` →
  `cd web && npm run typecheck && npm run test`.
- **위험**: (1) 기본값이 바뀌므로 기존 통합 테스트의 좌석 가정이 흔들린다 → 레거시 테스트는
  `seat_mode="legacy"`로 **명시**하고, 새 기본값은 새 테스트가 덮는다. (2) 룰봇이 통합 좌석에서
  역할 분기(`role=="COMMANDER"` → 함포·소티만)로 떨어지면 결정이 빈다 → 좌석 스펙(11종)으로 분기하고
  레거시 경로는 그대로 둔다. (3) 폴백이 모델 결정으로 세어지면 모의 성공이 된다 → `Decision.fallback`으로
  분리하고 metrics에 `fallback` 카운터를 따로 남긴다. (4) 폴백이 매 틱 12개 명령을 쏟으면 기존 예산
  테스트가 깨진다 → 폴백은 좌석당 1회 임계(3연속) 뒤에만 켜고, 레거시 좌석은 폴백 없음(현행 유지).

## 결과 (2026-12-16)

**한 줄**: 지휘가 진영당 **한 좌석**(`BLUE:TOC-C2`)으로 접혔고, 그 좌석이 COP 전체를 보고 11종 명령을
내며, 실패하면 **결정론 폴백**이 지휘를 잇는다. 레거시 3좌석은 `--seat-mode legacy`로만 돌고,
그 경로의 해시·호출 수는 P4-2 이전과 **한 비트도 다르지 않다**. `core/` 변경 **0줄**.

**계약**
- 좌석: `seat_id = "{SIDE}:TOC-C2"`, `role="COMMANDER"`(프로토콜 호환), `formation_id=None`(COP),
  `allowed_orders` 11종, `max_orders=12`, `valid_ticks=20`, `cadence=50`, 데드라인 2,000 ms(=20틱).
  기본 `--seat-mode c2`, `manifest.seat_mode`·`manifest.agents[].seat_id`·`metrics.seats`에 기록.
- 호출 수 계약: **27,000틱 → 540/진영**, **6,000틱 → 120/진영**(`seat.scheduled_calls`).
- 폴백: 타임아웃·어댑터 오류 **3연속**, 예산 소진 → 목표 인근 `defend`, MSR `SEVERED`면
  보급·공병 `resupply`, 나머지 `hold`(issuer `SYSTEM`, priority 2). `Decision.fallback`으로 표시하고
  `metrics.fallback`에 분리 계상 — 모델 결정 분모에서 뺀다.

**검증 (실측)**
| 항목 | 값 |
|---|---|
| `uv run pytest` | **371 passed** (기존 336 + 신규 35) |
| 1좌석 결정론 | east seed 7 · 600틱 2회 → 같은 해시 `04fb03f0077d7b3ec609045a` (승자 RED, 결정 24, 수락 226) |
| 호출 수 (실측) | 27,000틱 좌석 스케줄 **540/540**, 6,000틱 세계 전진 **120/120**, 룰봇 교전 4,293틱 **86/86**(=⌈4,293/50⌉) |
| 레거시 대조군 | east 600 `87a1bf789075b4e83f4e0737` · ridge 600 `f7e83a69f154a90235a10b47` · east 27,000 **4,292틱** `0734a634bcacddc688937160` — **P4-2 이전(main 503d526)과 동일**, 결정 72/72/518, 수락 326/325/1,559, 호출 36/36/259 |
| LLM·폴백 | C2 좌석 프롬프트가 `formation_id=None`·11종·`max_orders=12`·`valid_until=tick+20`을 받음, 3연속 타임아웃 뒤 폴백 주문이 나와 전부 `ACCEPT`(issuer `SYSTEM`) |
| 정적 검사 | ruff 0 / format 0 / mypy 0(50 files) / lint-imports 5 kept / `verify_spec` 21 checks |
| 웹 | `npm run typecheck` 0, `npm run test` 32 passed |
| T0 Evals 재측정 | 20매치, win_rate 0.50, `order_validity` 0.637(직전 0.649), 평균 종료 5,133틱 |

**판단·주의**
- **`fallback.py`는 `harness/`에 두었다.** 설계 §3.2 모듈 지도는 `agents/league/fallback.py`를 적었지만,
  P4-2에는 `agents/league/` 자체가 없다(COA·라우터는 P4-4~P4-6). 폴백은 "실패한 좌석의 결정을 하네스가
  이어받는" 회계(`Decision.fallback`·`metrics.fallback`)와 붙어 있으므로 P4-2에서는 하네스가 맞다.
  `agents/league/`가 생기는 단계에서 순수 함수만 옮기면 된다(지금은 import-linter상 이동 비용이 없다).
- **룰봇 분기는 역할이 아니라 좌석 스펙으로 한다**(`"move" in allowed_orders`). 역할 리터럴을 늘리면
  `protocol_version`이 올라가 리플레이·웹·인간 API가 따라오기 때문이다(§4.1). 레거시 사령관 좌석은
  5종만 받으므로 새 분기에 들어오지 않는다 — 두 경로가 섞이지 않는다.
- **cadence 소유자가 좌석으로 바뀌었다.** `DEFAULT_COMMANDER`/`DEFAULT_BATTALION`의 기본 cadence를
  비우고(None) 좌석이 150/30/50(레거시)·50(C2)을 공급한다. 설정이 `cadence_ticks`를 명시하면 그 값이
  이긴다(M-9 `cadence_shift` 경로). 레거시 매치의 해시·호출 수가 그대로인 것이 이 변경의 증거다.
- **기본값이 바뀌었으므로 기존 통합 테스트 일부를 명시적으로 옮겼다.** `test_llm_match.py`는
  역할 구조(사령관·부대장)를 검증하므로 `seat_mode="legacy"`로 고정했고, 단일 C2 좌석의 LLM 경로는
  새 테스트 2개(`test_c2_seat_llm_sees_cop_with_eleven_orders`, `test_c2_seat_falls_back_after_three_timeouts`)가
  덮는다. `test_server_api.py`의 스냅샷 상한(3 → 12)과 `test_evals_suite.py`의 좌석 필터는 새 기본값에
  맞춰 단언을 바꿨다 — 약화가 아니라 **바뀐 계약의 반영**이다.
- **`metrics.fallback`·`metrics.seats`는 추가 키**다. 기존 소비자(웹·Evals)는 안 쓰는 키를 무시한다.
- **밸런스는 건드리지 않았다.** P1-8 게이트(`scripts/run_balance_gate.py`)는 코어 스냅샷만 쓰므로
  영향이 없고, 레거시·C2 모두 시드 7~16에서 BLUE 10승이 나오는 **하네스 경로의 좌석 편향**이 이미
  있다(이번 변경 이전에도 동일). 밸런스 판단은 P4-10 실측으로 미룬다.
