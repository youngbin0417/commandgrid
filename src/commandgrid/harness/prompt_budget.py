"""프롬프트 하드 상한 2,200 — 조립·추정·압축 사다리·건너뛰기 (설계 §7, N-26, I-13, SD-4).

이 모듈이 지키는 것

- **상한은 넘겨 나가지 않는다.** 매 관측마다 실제로 조립한 바이트를 재고(`ceil(utf8_bytes/4)`,
  §7.2), 2,200을 넘으면 자르고, 다 잘라도 넘으면 **호출하지 않는다**(`SKIPPED` +
  `reason=prompt_over_cap`). 상한을 넘긴 채 "지켰다"고 쓰는 경로는 없다.
- **절삭은 결정론적이다.** 사다리는 위에서부터 차례로 내려가고(`L0 → L1d → L2 → L3 → L4`), 각 단계는
  payload 바이트의 순수 함수다. 같은 세계 → 같은 절삭 목록 → 같은 바이트(캐시·재현).
- **prefix는 매치 안에서 동결된다.** L3은 섹션 삭제만 하고, 고른 삭제 집합은 어댑터의 prefix
  캐시 키에 들어간다 — 경기 중에 다시 고르지 않는다(§7.5 "prefix 절삭 금지").
- **계상은 정직하다.** 건너뛴 호출은 `order_validity` 분자·분모에 넣지 않고
  `metrics.prompt_budget.skipped`로 따로 센다(모의 성공 금지, §7.4).

사다리(설계 §7.3)

| 단계 | 무엇을 하는가 | 어디서 |
|---|---|---|
| **L0** | as-is — 섹션·payload를 그대로 조립 | 항상 |
| **L1d** | 유닛 표의 **상수 열**을 `constant`로 접는다(행마다 반복되던 같은 값) | payload 절삭 |
| **L2** | `contacts` 24→12→8, `events` 12→8→4 (오래된 것부터) | payload 절삭 |
| **L3** | `playbook` → `memory` 섹션 삭제(접두 동결) | 어댑터 `static_prefix(drop=)` |
| **L4** | 그래도 넘으면 **호출하지 않는다** — `SKIPPED` + `prompt_over_cap` | 스케줄러 |

L1a(공중 직사각형 런)·L1c(`[x,y]` 섹터)·L1d(유닛 행 열 지향 표)는 **조립 시점에 이미 적용**되어
있다(`core/snapshot.py` `payload()`) — 런타임 절삭이 아니라 코드 변경 1회다. 그래서 사다리의 L1
자리에는 **아직 남은 유일한 유닛 행 손실압축**(상수 열 접기)이 남는다.

> 설계 §7.3의 **L1b(기본값 필드 생략, -95)는 넣지 않았다.** 열 지향 표가 행마다 필드 이름을 이미
> 없앴고(그 몫의 대부분), 기본값 열(`posture: "IDLE"`, `task: "HOLD"`)을 지우면 "전부 대기 중"이라는
> **정보**가 사라진다. 지금 payload는 시작 761토큰으로 가이드(890) 아래라 그 95토큰이 필요 없다.
> 총합이 상한에 닿는 중반에는 L1d가 상수 열을 `constant`로 접어 같은 절감을 **정보 손실 없이** 낸다.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final

from ..core.snapshot import estimate_tokens

#: 하드 상한(설계 §7.1, SD-4). 시즌 차원에서도 고정 — 설정으로 **낮출 수만 있다**(G-1).
PROMPT_CAP_TOKENS: Final[int] = 2200
#: 섹션별 상한(§7.1). 고정 섹션이 이 값을 넘으면 payload를 자르는 게 아니라
#: **요약 생성기를 고친다**.
SECTION_CAPS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "system": 750,
        "scenario": 55,
        "ontology": 165,
        "playbook": 240,
        "memory": 100,
        "snapshot": 890,
    }
)
#: L3이 지우는 순서(§7.3): 기억보다 플레이북 절이 먼저다. 지울 섹션이 없으면 그 단계는 건너뛴다.
L3_DROP_ORDER: Final[tuple[str, ...]] = ("playbook", "memory")
#: L2의 접촉·사건 상한 단계(§7.3). 접촉은 최신이 앞, 사건은 시간순이라 **자르는 쪽이 다르다**.
L2_CONTACT_STEPS: Final[tuple[int, ...]] = (12, 8)
L2_EVENT_STEPS: Final[tuple[int, ...]] = (8, 4)
#: 사다리 이름 — 기록(`prompt_budget.trims`)과 테스트가 같은 철자를 쓴다.
LADDER: Final[tuple[str, ...]] = (
    "L1d.unit_rows",
    *(f"L2.contacts_{keep}" for keep in L2_CONTACT_STEPS),
    *(f"L2.events_{keep}" for keep in L2_EVENT_STEPS),
    *(f"L3.{name}" for name in L3_DROP_ORDER),
)
#: 건너뛰기 사유(설계 §8.6 `prompt_over_cap`). 폴백 좌석은 이 사유로 지휘를 잇는다(§4.11).
OVER_CAP_REASON: Final[str] = "prompt_over_cap"


@dataclass(frozen=True)
class PromptBudget:
    """한 호출의 예산 계상(§7.4). `estimated_tokens`는 **보낸 바이트**에서 잰 값이다."""

    estimated_tokens: int
    sections: Mapping[str, int]
    trims: tuple[str, ...]
    over_cap: bool
    dropped: tuple[str, ...] = ()
    sections_over: tuple[str, ...] = ()

    @property
    def skipped(self) -> bool:
        """L4 — 이 관측은 모델을 부르지 않는다."""
        return self.over_cap

    @property
    def reason(self) -> str | None:
        return OVER_CAP_REASON if self.over_cap else None

    def record(self) -> dict[str, Any]:
        """`metrics.json`·로그 한 줄. 절삭 목록과 초과 여부를 숨기지 않는다."""
        return {
            "estimated_tokens": self.estimated_tokens,
            "sections": dict(self.sections),
            "trims": list(self.trims),
            "over_cap": self.over_cap,
            "dropped": list(self.dropped),
            "sections_over_cap": list(self.sections_over),
        }


@dataclass(frozen=True)
class PromptPlan:
    """조립이 끝난 프롬프트 + 그 계상. 어댑터는 이 바이트를 그대로 보낸다."""

    prefix: str
    payload: str
    budget: PromptBudget

    @property
    def skipped(self) -> bool:
        return self.budget.skipped


#: prefix 조립자 — 삭제 집합을 받아 prefix 바이트를 돌려준다(어댑터가 소유한다).
PrefixBuilder = Callable[[tuple[str, ...]], str]


def assemble(
    *,
    sections: Mapping[str, str],
    payload: str,
    build_prefix: PrefixBuilder,
    cap_tokens: int = PROMPT_CAP_TOKENS,
    section_caps: Mapping[str, int] = SECTION_CAPS,
) -> PromptPlan:
    """섹션·payload → 예산에 맞는 `PromptPlan`. 사다리를 **위에서부터** 내려간다.

    각 단계는 실제로 조립한 바이트를 다시 재고, 줄어들지 않으면 그 단계를 기록하지 않는다
    (효과 없는 절삭을 "했다"고 쓰지 않는다). 마지막 측정값이 곧 계상 값이다.
    """
    if cap_tokens < 1:
        raise ValueError("cap_tokens must be >= 1")
    dropped: tuple[str, ...] = ()
    trims: list[str] = []
    prefix = build_prefix(dropped)
    current_payload = payload
    best = _measure(prefix, current_payload)

    for stage in LADDER:
        if best <= cap_tokens:
            break
        name = stage.split(".", 1)[1]
        if stage.startswith("L3."):
            if name not in sections or name in dropped:
                continue
            candidate_drop: tuple[str, ...] = (*dropped, name)
            candidate_prefix = build_prefix(candidate_drop)
            candidate_payload = current_payload
        else:
            candidate_drop = dropped
            candidate_prefix = prefix
            candidate_payload = trim_payload(current_payload, stage)
        candidate = _measure(candidate_prefix, candidate_payload)
        if candidate >= best:
            continue
        prefix, current_payload, dropped = candidate_prefix, candidate_payload, candidate_drop
        trims.append(stage)
        best = candidate

    sections_final = {
        name: estimate_tokens(text) for name, text in sections.items() if name not in dropped
    }
    sections_final["snapshot"] = estimate_tokens(current_payload)
    over = tuple(
        name
        for name, tokens in sections_final.items()
        if name in section_caps and tokens > section_caps[name]
    )
    return PromptPlan(
        prefix=prefix,
        payload=current_payload,
        budget=PromptBudget(
            estimated_tokens=best,
            sections=sections_final,
            trims=tuple(trims),
            over_cap=best > cap_tokens,
            dropped=dropped,
            sections_over=over,
        ),
    )


def _measure(prefix: str, payload: str) -> int:
    """조립된 바이트의 토큰 추정 — prefix + payload(§7.2)."""
    return estimate_tokens(prefix) + estimate_tokens(payload)


def trim_payload(payload: str, stage: str) -> str:
    """payload 한 단계 절삭. **순수 함수** — 같은 입력이면 같은 출력이다.

    - `L1d.unit_rows`: 유닛 표에서 모든 행이 같은 값을 갖는 열을 `constant`로 접는다.
    - `L2.contacts_N`: 접촉을 최신 N건만 남긴다(오래된 것부터 버린다).
    - `L2.events_N`: 사건을 최근 N건만 남긴다(오래된 것부터 버린다).
    """
    data = json.loads(payload)
    if not isinstance(data, dict):  # payload는 언제나 객체다 — 아니면 계약 위반이다
        raise ValueError("prompt payload must be a JSON object")
    if stage == "L1d.unit_rows":
        _fold_constant_columns(data)
    elif stage.startswith("L2.contacts_"):
        data["contacts"] = _keep(
            data.get("contacts"), int(stage.removeprefix("L2.contacts_")), newest_first=True
        )
    elif stage.startswith("L2.events_"):
        data["events"] = _keep(
            data.get("events"), int(stage.removeprefix("L2.events_")), newest_first=False
        )
    else:  # 사다리 이름 오타를 조용히 넘기지 않는다
        raise ValueError(f"unknown prompt trim stage: {stage!r}")
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _keep(value: object, keep: int, *, newest_first: bool) -> object:
    """목록을 `keep`건으로 자른다. 접촉은 최신이 앞, 사건은 시간순이라 자르는 쪽이 다르다."""
    if not isinstance(value, list) or len(value) <= keep:
        return value
    return value[:keep] if newest_first else value[-keep:]


def _fold_constant_columns(data: dict[str, Any]) -> None:
    """L1d — 유닛 표의 상수 열을 `constant`로 접는다. 열은 사라지고 값은 한 번만 남는다."""
    table = data.get("own_units")
    if not isinstance(table, dict):
        return
    fields = table.get("fields")
    rows = table.get("rows")
    if not isinstance(fields, list) or not isinstance(rows, list) or len(rows) < 2:
        return
    kept: list[int] = []
    const: dict[str, object] = {}
    for index, name in enumerate(fields):
        values = {json.dumps(row[index]) if index < len(row) else "null" for row in rows}
        if name != "unit_id" and len(values) == 1:
            const[str(name)] = rows[0][index]
        else:
            kept.append(index)
    if not const:
        return
    table["fields"] = [fields[index] for index in kept]
    table["rows"] = [[row[index] for index in kept] for row in rows]
    table["constant"] = const


@dataclass
class PromptTelemetry:
    """`metrics.prompt_budget`의 재료 — 계획한 관측마다 한 번씩 쌓는다(§7.4).

    비율의 분모는 **계획한 관측 수**다. 건너뛴 호출도 계획에는 들어갔기 때문이다 — 분모에서 빼면
    초과율이 작아 보인다(모의 성공 금지).
    """

    planned: int = 0
    executed: int = 0
    skipped: int = 0
    estimates: list[int] = field(default_factory=list)
    trims: dict[str, int] = field(default_factory=dict)
    sections_max: dict[str, int] = field(default_factory=dict)
    sections_over: dict[str, int] = field(default_factory=dict)

    def note(self, plan: PromptPlan, *, executed: bool) -> None:
        budget = plan.budget
        self.planned += 1
        self.executed += 1 if executed else 0
        self.skipped += 0 if executed else 1
        self.estimates.append(budget.estimated_tokens)
        for trim in budget.trims:
            self.trims[trim] = self.trims.get(trim, 0) + 1
        for name, tokens in budget.sections.items():
            if tokens > self.sections_max.get(name, 0):
                self.sections_max[name] = tokens
        for name in budget.sections_over:
            self.sections_over[name] = self.sections_over.get(name, 0) + 1

    def summary(self) -> dict[str, Any]:
        """호출 수·절삭·초과 계상. 토큰 백분위는 `estimates`로 호출자가 계산한다."""
        return {
            "planned": self.planned,
            "executed": self.executed,
            "skipped": self.skipped,
            "over_cap": self.skipped,
            "over_cap_rate": round(self.skipped / self.planned, 4) if self.planned else 0.0,
            "trim_rate": round(sum(self.trims.values()) / self.planned, 4) if self.planned else 0.0,
            "trims": dict(sorted(self.trims.items())),
            "sections_max": dict(sorted(self.sections_max.items())),
            "sections_over_cap": dict(sorted(self.sections_over.items())),
            "estimates": list(self.estimates),
        }


def estimate_sections(sections: Mapping[str, str]) -> dict[str, int]:
    """섹션 텍스트 → 토큰 추정. 테스트·리포트가 같은 식을 쓰도록 한 곳에 둔다."""
    return {name: estimate_tokens(text) for name, text in sections.items()}


def aggregate(estimates: Sequence[int], caps: Mapping[str, int] = SECTION_CAPS) -> dict[str, Any]:
    """토큰 추정 분포 — `metrics.prompt_budget.estimated_tokens`(§7.4의 p50·p95)."""
    ordered = sorted(estimates)
    return {
        "p50": _quantile(ordered, 50),
        "p95": _quantile(ordered, 95),
        "max": ordered[-1] if ordered else 0,
        "samples": len(ordered),
        "cap_tokens": PROMPT_CAP_TOKENS,
        "snapshot_cap": caps["snapshot"],
    }


def _quantile(ordered: Sequence[int], q: float) -> float:
    """정렬된 표본의 선형 보간 백분위(`runner.percentile`과 같은 정의)."""
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return float(ordered[0])
    position = (len(ordered) - 1) * min(100.0, max(0.0, q)) / 100.0
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    fraction = position - low
    return round(ordered[low] + (ordered[high] - ordered[low]) * fraction, 1)
