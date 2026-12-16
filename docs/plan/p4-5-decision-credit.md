# Phase 4 P4-5 — 결정 단위 신용 `credit_milli`·`credit.{SIDE}.jsonl` (계획·결과, 2026-12-16)

> **번호 메모.** 이 작업은 브리프에서 "P4-4 결정 단위 텔레메트리"로 지칭됐지만, 저장소의 SPEC §10과
> 설계서 §13에서 **P4-4는 모멘트 라우터**(`routing.jsonl`), **P4-5가 결정 단위 신용**이다. 라우터 행을
> 덮어쓰지 않기 위해 내용(결정 단위 신용 + `credit_milli` + 결정론 + 승패 역전 + runs 저장)은 그대로
> 구현하고, 문서·파일 이름은 로드맵 번호(P4-5)를 따랐다. 브리프가 인용한 `decision_records`는 설계서의
> **`DecisionTrace`/`credit.{SIDE}.jsonl`**(§9.2·§9.6)에 해당한다.

- **목표**: 결과 1비트(승패) 대신 **결정 직후 창**의 국지 델타로 결정 하나하나의 신용을 낸다(설계 §9, F-5,
  SD-5). 모든 값은 **정수 `credit_milli`**([-1000, 1000])이고, 신용은 **가치함수가 아니라 순위·근거
  신호**다. 패배한 판에도 좋은 결정은 양수, 승리한 판에도 나쁜 결정은 음수여야 한다.
- **건드릴 파일**:
  - 신규 `src/commandgrid/harness/credit.py` — `SideView`(자기 진영 시야 지표), `DecisionInput`/`DecisionRecord`,
    `score_window`(§9.4 산식), `CreditBook`(창 열기·닫기·분할·절단·워밍업·요약·sha256).
  - 수정 `harness/scheduler.py`(결정별 `decision_seq`·프롬프트 추정 토큰·토큰·비용 계상), `harness/router.py`
    (판정 명령에 `(side, decision_seq)` 조인 키), `harness/runner.py`(틱 시야 관측·행 기록·아티팩트·`metrics.credit`·
    `manifest.credit`), `harness/artifacts.py`(`credit.{SIDE}.jsonl` 화이트리스트·기록/읽기·리포트 행),
    `harness/__init__.py`, `evals/metrics.py`·`evals/report.py`(`credit_mean_milli` 병기), `scripts/verify_spec.py`
    (런타임 모듈 등재).
  - 문서 `SPEC.md` §10 P4-5 행, 설계서 §9.6·§13 P4-5 행, `AGENTS.md`(현재 단계), `README.md`.
- **테스트**:
  - `tests/unit/test_harness_credit.py`(12) — 패배 판 좋은 결정 > 0, 승리 판 나쁜 결정 < 0, **승자만 뒤집으면
    행 동일**, 중복 창 균등 분할, 무명령 결정 0, 타임아웃 -60, 절단·워밍업 집계 제외, 행 수 == 결정 수,
    접촉 없이는 상대 부대 안 보임, 범위 계약.
  - `tests/integration/test_credit_match.py`(5) — 같은 시드 2회 `credit.{SIDE}.jsonl` **바이트 동일**,
    행 수 == 결정 수, `metrics.credit.digest` == 파일 sha256, 매니페스트 계약, 패배한 BLUE의 양수 결정,
    리포트 행.
- **검증 명령**: `uv run pytest` → `uv run ruff check .` → `uv run ruff format --check .` →
  `uv run mypy --strict src` → `uv run lint-imports` → `uv run python scripts/verify_spec.py`.
- **위험**:
  1. **벽시계 값이 행에 들어가면 재현이 깨진다** — 호출 지연(`latency_ms`)은 행에 넣지 않고 판정(`status`·
     `late`)만 싣는다. 지연 분포는 `metrics.decision_latency_ms`에 그대로 남는다.
  2. **겹치는 창의 이중 계산** — 델타를 겹치는 결정 수로 나눈다. 반올림은 가중합에서 **한 번만** 하므로
     (`// (1000*share)`) 재계산이 같은 값을 낸다.
  3. **무명령·기각 결정의 무임승차** — `issued=0`은 교환·목표·보급·통신 항과 `validity_milli`가 0이다.
     남는 것은 `late` 항뿐이다.
  4. **정보 격리** — 상대 손실 크기를 읽지 않는다. 접촉 기억에 있는 적 부대의 생존/전멸만 센다(§9.5).
  5. **재계산 CLI(`cg opeval credit`)는 P4-4 이후** — 결정 경계가 `routing.jsonl`에 있어야 재생이 창을 다시
     열 수 있다. 그때까지의 동일성 보증은 같은 시드 재실행 바이트 비교다.

## 결과 (2026-12-16)

**한 줄**: 결정마다 `+150`/`+300`틱 창을 열어 교환·목표·보급·통신·유효명령률·지연을 정수 `credit_milli`로
접고, `runs/{id}/credit.{SIDE}.jsonl`(진영별 투영)과 `metrics.credit`으로 남긴다. 같은 설정·같은 시드
두 판의 행 파일은 **바이트 수준으로 같고**, 패배한 판에도 양수 신용 결정이 있다. `core/` 변경 **0줄**,
`golden/*` 불변.

**계약**
- **창**: `W_short=150`, `W_long=300`, `WARMUP=300`(설계 §9.3). 창은 **판정 틱**(하네스가 결정을 회수한 틱)에
  열린다 — 지연이 신용에 섞이지 않는다.
- **분할**: 같은 진영에서 창이 겹치는 결정 수(자기 포함, `issued>0`만 모집단)로 델타를 균등 분할.
- **절단**: 교전 종료로 닫는 틱이 없으면 마지막 시야로 닫고 `truncated=true` — 원자료에 남기고 집계에서 뺀다.
- **산식**(§9.4 그대로, 전부 정수): `own_loss = lost*1000//max(1,open)`, `kill = min(1000, 250*kills)`,
  `exchange = clamp(kill-own_loss)`, `objective = clamp(Σw·Δ*250)`, `msr = clamp(Δ)`, `comms = clamp(Δ, ±20)`,
  `validity = clamp(permille-900)`, `late = -1000`, 가중 `400/300/100/80/60/60`,
  `credit = (Σw·term + share*(60*validity + 60*late)) // (1000*share)`, `total = (3*short + 2*long)//5`.
- **행**(`DecisionTrace`, §9.2): 식별(`side`·`seat_id`·`decision_seq`·`tick`·`tier`·`status`), 명령(`issued`·
  `accepted`·`rejected_by_reason`·`order_ids`), 프롬프트·토큰·비용, 창(`window_short/long`·`truncated_*`·
  `share_denominator_*`), 국지 델타(자기 손실·확인 격추·목표 변화·MSR·통신), `validity_permille`·`late`,
  `credit_milli_short/long/credit_milli`, `eval_eligible`.
- **저장**: `credit.BLUE.jsonl`·`credit.RED.jsonl`(진영별, §9.5·§9.6), `metrics.credit`(§9.8 축약:
  `mean_milli`·`by_side`·`p10/p50/p90`·`by_status`·`by_tier`·`samples`·`excluded_*`·`rows`·`positive/negative`·
  `digest`), `manifest.credit`(창·워밍업·스키마·파일).
- **`tier`**: 라우터(P4-4) 이전이라 전 결정이 `"fixed"`다. 라우터가 붙으면 `fast`/`deep`이 이 필드에 들어간다.

**실측 (T0, 룰봇 1좌석)**

| 실행 | 결과 | 결정 | 행(BLUE/RED) | samples | 제외(워밍업/절단) | mean | BLUE/RED | p10/p50/p90 |
|---|---|---|---|---|---|---|---|---|
| 1,200틱 (east, seed 7) | RED 승 | 48 | 24/24 | 26 | 12/10 | +5 | +2/+9 | 5/6/9 |
| 6,000틱 (east, seed 7) | BLUE 승(전멸, 4,293틱) | 172 | 86/86 | 148 | 12/12 | -14 | -3/-24 | -41/-13/6 |

- **행 수 == 결정 수**: 48 == 48, 172 == 172 (`SKIPPED` 포함).
- **재현**: 같은 설정 두 판 `cmp` → `credit.BLUE.jsonl`·`credit.RED.jsonl` **동일**. `metrics.credit.digest`
  (sha256)도 동일하며 파일 sha256과 같다(테스트).
- **승패 역전**: 1,200틱 판은 BLUE 패배인데 BLUE 결정 중 양수 신용이 있다(통합 테스트가 단언). 단위 테스트는
  같은 델타에 승자만 뒤집은 두 장부의 행이 **완전히 같다**는 것을 확인한다.

**검증 (실측)**
| 항목 | 값 |
|---|---|
| `uv run pytest` | **412 passed** (기존 395 + 신규 17) |
| ruff / format | 오류 0 / 변경 0 |
| `mypy --strict src` | 오류 0 (52 files) |
| `lint-imports` | 계약 5 kept |
| `verify_spec.py` | 21 checks passed (런타임 25 modules 등재, `harness/credit.py` 포함) |
| 웹 | `web/` 변경 **0줄**. 이 환경에 Node.js가 없어 `npm run typecheck`·`test`는 실행하지 못했다(PR 본문에 기재) |
| 코어 | `src/commandgrid/core/` **0줄**, `golden/*` 불변 |

**판단·주의**
- **벽시계 지연은 행에 넣지 않았다.** 넣으면 같은 시드 두 판이 갈라져 "결정론 재현" 계약이 깨진다. 행에는
  판정(`status`·`late`)과 토큰·비용만 싣고, 지연 분포는 기존 `metrics.decision_latency_ms`에 남긴다.
- **`late`는 지금 `status == TIMEOUT`의 파생값**이다. 설계 §9.2는 `routing.jsonl`의 `deadline_margin_ms`를
  적는다 — 라우터(P4-4)가 붙으면 그 필드에서 읽고, 그 전까지는 타임아웃 판정이 같은 정보를 담는다.
- **무명령 결정의 원자료 델타는 남긴다.** 점수에는 자기 몫이 없지만(§9.3), 그 창에 무엇이 일어났는지는
  행에 보인다 — 진단에 쓰고, 재계산 때 산식만 다시 적용하면 된다.
- **`metrics.credit.mean_milli`는 진영을 섞은 값**이다. 진영 비교는 `by_side`, 표에는 `credit_mean_milli`
  (evals)를 병기한다. 어느 쪽도 **단독 인용 금지**(§9.7).
- **PR 크기**: 신규 모듈 + 하네스·평가 연동으로 코드 약 880줄(테스트 제외) — N-20의 400줄을 넘는다.
  한 단계(P4-5)를 끝내는 데 필요한 최소 집합이고, 결정 행 스키마가 이 PR의 관심사다. 분할 제안:
  `credit.py`는 §9.4 산식·§9.6 저장이 한 파일에 있어야 재계산 동일성이 검증된다.
