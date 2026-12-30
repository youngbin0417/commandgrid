# 암묵 계약 명시 — Phase 4 감사에서 드러난 "정의 없음" 7건

| 항목 | 값 |
|---|---|
| 문서 종류 | **계약 정리(확정)** — 감사(#19~#35, #37)에서 구현이 갈라진 자리를 한 곳에 못 박는다. 아직 코드에 없는 항목은 하단 미해결 표에만 남긴다 |
| 작성 | 2026-12-16 초안(PR #40, 기준 커밋 `27b2ee3`) · 2026-12-29 검토·확정(#38 — §1·§2 코드 대조, §2 미구현 2건 구현, 해결 PR 번호 정합) |
| 짝 문서 | [`SPEC.md`](../../SPEC.md)(제품·프로토콜 계약), [`AGENTS.md`](../../AGENTS.md)(규칙·경계), [`self-evolving-agent-league.md`](self-evolving-agent-league.md)(설계 v0.3) |
| 성격 | 여기는 **결정 문서가 아니라 정의 문서**다. 값을 정하지 않고 "무엇을 무엇으로 정의하는가"만 고정한다. 값·임계값은 각 설계 절(§4.4, §10.6 등)과 `season.toml`이 권위를 갖는다 |

> **왜 필요한가**: 아래 7자리는 문서에 정의가 없어서 구현이 **각자 다르게** 해석했다. 그 결과가
> 이슈 #26(보류 중 예비대 통과)·#27(증거 미바인딩)·#29·#31·#32·#33·#34·#35·#37이다. 코드를
> 고치기 전에 "이 용어는 무엇을 뜻하는가"를 먼저 고정한다.

---

## 1. 집행(execution)의 정의

**문제**: 승인 큐에는 세 시점이 있고, 코드가 시점마다 다르게 "집행"을 판단한다(#26, #37).

| 용어 | 정의 |
|---|---|
| **제출(submitted)** | COA가 큐에 들어와 트리거 판정을 받은 상태. 아무것도 엔진에 닿지 않는다 |
| **보류(held)** | 고영향 트리거가 걸려 오퍼레이터 결정을 기다리는 상태. 엔진에 닿지 않는다 |
| **승인(approved)** | 오퍼레이터가 결정을 내렸다. **아직 집행이 아니다** — 주입 대기열에 있을 뿐이다 |
| **집행(executed)** | 명령이 엔진에 주입되는 시점. 두 경로뿐이다: ① 미보류로 `consider`에서 즉시 통과(`admitted`), ② 승인·수정·`auto_approve` 후 `drain(tick)`이 꺼낸 시점 |

**계약**
- 상태 전이 중 **`_committed_reserve` 같은 "이미 일어났다"는 부수 상태는 집행 시점에만 갱신한다.**
  제출·보류·기각·만료는 집행이 아니다.
- "집행된 항의 부대"를 식별할 때는 **`core.orders.target_unit_id(order)` 한 곳만 쓴다**
  (`unit_id`·`battery_id`·`supplier_id`·`receiver_id`, `spotter_id` 제외). 트리거 판정
  (`triggers_by_action`의 `action.unit_id`)과 **같은 함수**여야 한다 — 다르면 #37처럼
  포병·보급 예비대가 영구 재보류된다.
- 같은 틱에 승인·집행이 끝나지 않으면 다음 COA는 다시 물을 수 있다. 그것이 **의도된 동작**이다(N-29).

> **검토 확인(2026-12-29, #38)** — 위 4상태·계약은 현재 코드와 일치한다.
> - `consider`는 `admitted`에만 `_commit_reserve`를 호출하고 `held`는 `_pending`에만 넣는다(`harness/approval.py`).
>   표의 ① "미보류로 `consider`에서 즉시 통과"에는 `A-1` 정책이 감사 행(`auto_approved`)만 남기고
>   통과시키는 항도 포함된다.
> - `resolve`(`approve`·`modify`)와 `expire`(`on_timeout="auto_approve"`)는 `_deliveries`(주입 대기열)에
>   넣을 뿐이고, `drain(tick)`이 꺼낼 때 `_commit_reserve`를 호출한다 — 표의 ② 경로다.
> - 부대 식별은 `target_unit_id`(`core/orders.py`)이며 `CoaAction.unit_id`(`coa.py`)와 `_commit_reserve`가
>   모두 이 함수를 쓴다 — `triggers_by_action`이 읽는 `action.unit_id`와 같은 함수라는 계약이 지켜진다.

**관련 이슈**: #26, #37(해결, PR #41)

---

## 2. 증거가 stale이 되는 조건

**문제**: #27로 `gate.json`은 후보·번들·`bundle_hash`에 묶였지만, 그 밖의 무효화 조건이 정의돼 있지 않다.

**계약**
- 승격 증거는 **그 후보의 그 번들, 그 게이트 실행**에 묶인다. 아래 중 하나라도 바뀌면 증거는 **무효**다.

| 무효화 조건 | 현재 구현 |
|---|---|
| 후보 디렉터리 재생성(`write_bundle`) | `STALE_EVIDENCE_FILES`에 따라 `gate.json`·`archive.json` 삭제 (#27) |
| 번들 내용 변경 → `bundle_hash` 불일치 | `promote()`가 거부 (#27) |
| 다른 후보·다른 번들의 `gate.json` | `promote()`가 `candidate`·`bundle_id`를 대조해 거부 (#27) |
| `gate.json` 본문 수기 편집 | `load_verdict`가 `digest` 재계산 대조로 거부 (#27). CLI `promote`는 `digest` 불일치·JSON 파손도 예외를 밖으로 흘리지 않고 `승격하지 않았습니다`(exit 1)로 처리 (#38) |
| **승격 후 번들 변조** — 포인터가 가리키는 세대의 해시 불일치 | `resolve_bundle`이 `pointer.json`의 `bundle_hash`와 대조해 `BundleError` (#34, `27b2ee3`) |
| **시즌 재실행(같은 번들, 새 판정)** | `promote()`가 `season_dir/season.json`에서 `season_result_hash`를 다시 계산해 증거와 대조 — `season.json`이 새 결과로 덮어쓰이면 옛 `gate.json`은 stale이라 거부 (#38) |
| **프롬프트·플레이북·메모리만 바뀐 번들** | `bundle_hash`가 바뀌므로 `promote()`가 거부 |
| **시나리오·시드·앵커 변경** | `promote()`가 `season.json`에서 `season_spec_hash`를 다시 계산해 증거와 대조 — 스펙을 바꿔 재실행하면 스펙 해시가 달라져 옛 `gate.json`은 거부 (#38) |
| **해시 필드가 없는 옛 `gate.json`·`season.json` 부재/파손/스키마 불일치** | `promote()`가 fail-closed로 거부(§3) — `cg opeval gate`를 다시 돌려 새 증거를 만든다 (#38) |

- 증거 파일 목록은 **하드코딩하지 않고 한 상수로** 둔다 — `evals/opeval/bundle.py`의
  `STALE_EVIDENCE_FILES = ("gate.json", "archive.json")`이며, `write_bundle`이 후보 재생성 시
  이 목록의 파일을 지운다. 새 증거 종류가 생기면 그 상수에 추가하는 것이 계약이다.
- **시즌 바인딩 해시 둘**(`gate.json`의 `season_spec_hash`·`season_result_hash`, `season.py`의
  `result_hashes`·`stored_result_hashes`가 계산):
  - `season_spec_hash` = `SeasonSpec.as_dict()`의 정규 JSON(`sort_keys`·공백 없음) sha256. 시나리오·
    진화/held-out 시드·참가자·앵커 목록·`swap`·틱·`cadence_ticks`·`rungs`·`provider_mode`·`pacing_ms`·
    `budget` 등 스펙 전체를 포함한다.
  - `season_result_hash` = `season.json` 본문(`result_payload`: `season` 스펙 + `entrant` 번들 +
    `rungs` 요약 + `rows` 전 교전 행 + `truncated`·`stopped_reason`·`budget`·`anchor_pins`)의 sha256.
  - 둘 다 콘텐츠 해시라 벽시계·UUID를 넣지 않는다 — 같은 입력으로 두 번 실행하면 `season.json`과
    `gate.json`의 바이트·`digest`가 모두 같다(결정론, SPEC P4-8).
- **권위 기록은 `season.json`이다**: 한 시즌 디렉터리에 `season.toml`과 `season.real.toml`이 공존할
  수 있어 어떤 TOML이 실행됐는지 추정하지 않는다. `season.toml`만 고치고 실행하지 않았다면
  `season.json`과 `gate.json`은 여전히 같은 실행을 가리키므로 유효하다. 다시 실행(`cg opeval run`·
  `cg opeval gate`)해 `season.json`을 바꾸면 옛 `gate.json`은 자동으로 무효다. `season.json` 수기
  편집도 해시 불일치로 걸린다(해시 재계산을 우회할 수 있는 것은 `gate.json` `digest`까지 다시 만든
  경우뿐이며, 이는 사람의 위조이지 시스템 오류가 아니다 — 승격은 사람 승인 SD-6).
- **`season.json`은 시즌 디렉터리의 마지막 실행이다**: `run`과 `gate` 모두 시즌 TOML과 같은 디렉터리의
  `season.json`을 덮어쓴다. 다른 후보를 같은 디렉터리에서 `gate`하면 `season.json`이 그 후보의 결과로
  바뀌어 **앞 후보의 `gate.json`도 stale**이 된다. 승격할 후볼별로 시즌 디렉터리를 나누거나, 승격할
  후보의 `gate`를 마지막에 실행한다(`season.g000.json`처럼 이름을 바꿔 보존한 사본은 대조 대상이 아니다).
- `archive.promote`는 `season_dir`을 **필수 keyword-only 인자**로 받는다. CLI `cg opeval promote`는
  `gate.json` 위치(`<season>/generations/<candidate>/gate.json`)에서 `season_dir`을 유도해 넘긴다.

**관련 이슈**: #27, #34(해결), #38(§2 미구현 2건 해결)

---

## 3. "증거 없음 ≠ 통과"

**문제**: #33 — `verify_replay`가 `hashes.json` 부재 시에도 `ok=True`(`checked_hashes=0`)를 돌려줬다.
`27b2ee3`에서 0건이면 `ok=False`·`reason="no recorded hashes to verify"`로 바뀌었다.

**계약**
- 검증·게이트·승격은 **입력 증거가 없으면 통과가 아니라 `미판정`/`실패`**다.
  `checked_hashes == 0`, `rows == 0`, `gates == ()` 같은 **vacuous pass는 금지**한다.
- 판정이 필요 없는 경우(대상 없음)는 **통과와 구별되는 제3의 상태**로 표현한다.
  예: `status="not_applicable"`, `ok=False, reason="no_evidence"`.
- vacuous pass는 조용히 삼키지 않고 **감사 행에 남긴다**(I-15: 절단을 숨기지 않는다).

**관련 이슈**: #33(해결)

---

## 4. 정보 격리 경계(I-6)의 화이트리스트

**문제**: #31 — fog 뷰 WebSocket이 상대 진영 이벤트(섹터·요약)를 그대로 보냈다. `27b2ee3`에서
`server/ws.py`의 `_event_visible`이 송신 경계 한 곳에서 걸러낸다(자기 진영·중립 이벤트만, `spectator`는 전부).

**계약**
- 상대 진영에 나갈 수 있는 것은 **화이트리스트로만** 허용한다. 기본값은 **차단**이다.
- 화이트리스트는 이벤트 종류 목록과 **공개 가능 여부**를 한 표로 관리하고, 뷰 코드가 아니라
  **송신 경계 한 곳**에서 적용한다(뷰마다 걸러내지 않는다).
- 판정 기준은 코어의 `FogOfWarSnapshot` 리댁션과 **같은 규칙**이어야 한다 — 스냅샷에는 없는 것이
  WS로 나가서는 안 된다.

**관련 이슈**: #31(해결)

---

## 5. 설정 키의 권위(authority)

**문제**: #35 — `season.toml`의 `cadence_ticks`가 무시되고, `real` 시즌의 `pacing_ms` 요구도 강제되지 않는다.
문서에는 값이 있는데 코드가 읽지 않으면 **문서가 거짓말**을 한다.

**계약**
- 스펙·설계 문서에 선언된 설정 키는 **런타임이 실제로 읽고 강제해야 한다**. 읽지 않는 키는 문서에서 지운다.
- 권위 있는 값의 출처는 **한 곳**이다: 문서에 적힌 값과 코드가 쓰는 값이 다르면 버그다.
- 이 괴리는 **사람이 아니라 `scripts/verify_spec.py`가 검사**한다 — 선언된 키 목록과 실제 사용처를 대조.
- 강제 방식은 두 가지뿐이다: ① 값을 읽어 동작에 반영, ② 위반 시 거부(`ValueError`).

**해결**(PR #44, #35): `SeasonSpec.cadence_ticks`가 `config_for` → `side_spec`을 거쳐 양 진영 C2 좌석
`AgentSpec.cadence_ticks`에 적용되고, `provider_mode == "real"`에서 `pacing_ms != TICK_MS(100)`은
`SeasonError`로 거부된다. `scripts/verify_spec.py`가 설계 §11.1의 `[season]` 키와 `SeasonSpec` 필드·
커밋된 시즌 파일을 대조한다.

**관련 이슈**: #35(해결)

---

## 6. 규칙의 적용 조건

**문제**: #29 — R-3/R-6가 **항상** 거부한다. 조건부인지 무조건인지 정의가 없어서 실전에서 죽은 규칙이 된다.

**계약**
- 모든 규칙은 **적용 조건을 명시**한다: `무조건` / `조건부(조건식)` / `사용 안 함`.
- "무조건"인 규칙은 스펙에 **그렇게 적혀 있어야** 하고, 테스트가 무조건성을 확인한다.
- 조건이 필요한데 조건이 없으면 구현하지 않는다 — 조용히 항상 거부하는 규칙은 **없는 것보다 나쁘다**(거짓 안전).

**관련 이슈**: #29(미해결)

---

## 7. 용어 사전

| 용어 | 정의 | 혼동 주의 |
|---|---|---|
| **후보(candidate)** | 승격 후보가 되는 한 세대(디렉터리). 이름은 세대 번호 | 번들이 아니다 |
| **번들(bundle)** | 에이전트 구성 전체 — 플레이북·메모리·프롬프트·지문. `bundle_hash`로 식별 | 후보를 담는 그릇 |
| **세대(generation)** | 번들의 진화 단계. `generations/<n>/` | 후보 = 세대 디렉터리 하나 |
| **증거(evidence)** | 게이트가 남긴 판정 파일(`gate.json`). **그 후보의 그 번들·그 시즌 실행에 묶인다**(§2) | 다른 후보·재실행 전 증거로 승격 불가 |
| **승격(promote)** | 포인터를 한 세대에서 다른 세대로 옮기는 것. **사람이 한다**(SD-6) | 게이트 통과 ≠ 승격 |
| **포인터(pointer)** | `pointer.json` — 현재 활성 세대를 가리킨다. **가리키는 대상의 `bundle_hash`와 일치해야 한다** | `resolve_bundle`이 대조한다(#34) |
| **앵커(anchor)** | 고정 기준선. 승격 게이트의 비교 대상 | 동결 상태 |
| **provider_mode** | `real` / `fixture`. **승격 근거는 `real`만**(I-10) | fixture 성공은 성능이 아니다 |

**관련 이슈**: #27, #34(해결)

---

## 미해결(정의는 했으나 구현이 없는 것)

| # | 자리 | 이슈 |
|---|---|---|
| §6 | R-3/R-6 항상 거부 | #29 |
| — | 고정 앵커 시즌 간 승계·업그레이드 기록(B) | #30 (A 시즌 내 핀·교전 기록·G-13은 PR #48에서 해결 / B만 미해결 — 사용자 판단 필요) |

**해결된 것** (`27b2ee3`, PR #39): §2 포인터 `bundle_hash` 대조(#34) · §3 vacuous pass 차단(#33) ·
§4 fog 이벤트 격리(#31).

**해결된 것** (PR #41): §1 `_commit_reserve` 부대 식별 — `target_unit_id` 사용(#37) · 게이트 진영 귀속(#28) ·
앵커 신용 ≤0 회귀 플래그(#32).

**해결된 것** (PR #43): 게이트 호출 0회 후보 처리 — 폴백 결정 게이트 G-12(#19).

**해결된 것** (PR #44, #35): §5 설정 키 권위 — `cadence_ticks` 반영·`real` `pacing_ms` 강제·
`verify_spec.py` 대조(#35).

**해결된 것** (PR #48, #30 A): 고정 앵커 시즌 내 바이트 동결 — 시즌 시작 앵커 `bundle_hash` 핀·교전 기록·
G-13 동결 게이트(#30 A). 시즌 간 승계(B)는 미해결로 남는다.

**해결된 것** (이번 PR, #38): 문서 검토·확정 및 §2 시즌 바인딩 — `gate.json`에 `season_spec_hash`·
`season_result_hash`를 기록하고 `promote()`가 `season_dir/season.json`의 해시와 대조해 시즌 재실행·
시나리오·시드·앵커 변경·해시 없는 옛 증거·없거나 손상된 `season.json`을 모두 거부한다.
