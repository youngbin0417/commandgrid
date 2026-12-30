"""리플렉터 — 진영별 투영 → 결정론 실패 분류 → 상한 강제 개선 제안 (설계 §10.2~§10.5, P4-7).

지휘 에이전트의 세대는 **결과 1비트(승패)가 아니라 판단 단위의 실패**로 고친다. 이 모듈이 그
첫 단계(`diagnose` → `propose`)이고, 적용·게이트·승격은 P4-8의 몫이다(§10.1). 이 모듈이 지키는 것

- **판정은 결정론이다**(§10.1 "LLM 판정 금지"). 분류는 아티팩트 행의 정수 필드만 임계값과
  비교한다. 같은 입력이면 같은 분류·같은 제안·같은 `proposal_id`가 나온다(반영 다이제스트).
- **진영 밖을 읽지 않는다**(I-6, §9.5·§10.2). 입력은 **진영별 투영 파일**뿐이다 —
  `credit.{SIDE}.jsonl`·`coa.{SIDE}.jsonl`·`orders.{SIDE}.jsonl`·`events.{SIDE}.jsonl`과 자기 진영
  행만 남긴 `routing.jsonl`·`operator.jsonl`. 전체 `orders.jsonl`·`events.jsonl`과 상대 투영 파일은
  **경로 화이트리스트**가 거부한다(테스트가 요청 이름을 기록해 확인한다).
  `metrics.json`은 두 진영 집계가 한 파일에 섞여 있어 읽지 않는다 — 필요한 수치는
  `credit.{SIDE}.jsonl` 행에서 다시 센다(지표는 파생값이고, 원자료가 진영별이면 누수가 없다).
- **상한을 스스로 강제한다**(§10.4 "모든 연산은 상한을 스스로 강제하고 초과 시 `None`"). 프롬프트
  섹션 상한(§7.1)은 `harness/prompt_budget.py`의 값을 **그대로 재사용**하고(상한을 복제하지 않는다),
  파라미터 연산은 티어·타임아웃·출력·임계값·cadence·`max_orders`·승인 정책·트리거의 허용 범위를
  검사한다. 상한을 올려 "예산 준수"를 만드는 경로는 없다(N-23).
- **근거 없는 제안은 없다**(I-8). 제안마다 `failure_class`·표본 수·신용 하위 결정(§9.7)을
  `evidence`에 싣는다. 신용은 **순위·근거용**이고 가치함수가 아니다(§9.4).
- **번들을 고치지 않는다**(§3.2). 산출물은 `proposals.jsonl` 한 파일이다.

분류 17종은 설계 §10.3 표 전 행이다(v0.1 13 + v0.2 `credit_negative_cluster` + v0.3
`operator_reject_repeat`·`approval_stale`·`rationale_unverified`). 제안 17종은 §10.4 표 전 행
(M-1~M-11, R-1~R-6)이다. 브리프·SPEC의 "16종 · 13종"은 표 행 수와 1/4 차이가 있어 표를 따랐다
(`docs/plan/p4-7-reflector.md` 숫자 메모).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Literal, Protocol

from ...agents.league.coa import TRIGGER_KINDS
from ...core.ids import Side
from ...core.snapshot import estimate_tokens
from ...harness.approval import APPROVAL_POLICIES, ApprovalPolicy
from ...harness.credit import percentile_int
from ...harness.prompt_budget import PROMPT_CAP_TOKENS, SECTION_CAPS

# ---------------------------------------------------------------------------
# 어휘 — 설계 §10.3(분류) · §10.4(제안)
# ---------------------------------------------------------------------------

#: 실패 분류(설계 §10.3 표 전 행, 17종). 순서가 판정·출력 순서다(결정론).
FailureClass = Literal[
    "timeout_deadline",
    "timeout_adapter",
    "schema_drop",
    "reject_out_of_range",
    "reject_wrong_platform",
    "reject_comm_severed",
    "human_lock_clash",
    "duplicate_fire",
    "idle_no_orders",
    "intent_drift",
    "msr_neglect",
    "air_waste",
    "tier_mismatch",
    "credit_negative_cluster",
    "operator_reject_repeat",
    "approval_stale",
    "rationale_unverified",
]

FAILURE_CLASSES: Final[tuple[FailureClass, ...]] = (
    "timeout_deadline",
    "timeout_adapter",
    "schema_drop",
    "reject_out_of_range",
    "reject_wrong_platform",
    "reject_comm_severed",
    "human_lock_clash",
    "duplicate_fire",
    "idle_no_orders",
    "intent_drift",
    "msr_neglect",
    "air_waste",
    "tier_mismatch",
    "credit_negative_cluster",
    "operator_reject_repeat",
    "approval_stale",
    "rationale_unverified",
)

#: 변이 연산(설계 §10.4 표 전 행, 17종). M=구조·파라미터, R=반성 변이(근거 필수).
OperatorId = Literal[
    "M-1",
    "M-2",
    "M-3",
    "M-4",
    "M-5",
    "M-6",
    "M-7",
    "M-8",
    "M-9",
    "M-10",
    "M-11",
    "R-1",
    "R-2",
    "R-3",
    "R-4",
    "R-5",
    "R-6",
]

OPERATORS: Final[tuple[OperatorId, ...]] = (
    "M-1",
    "M-2",
    "M-3",
    "M-4",
    "M-5",
    "M-6",
    "M-7",
    "M-8",
    "M-9",
    "M-10",
    "M-11",
    "R-1",
    "R-2",
    "R-3",
    "R-4",
    "R-5",
    "R-6",
)

#: 연산 이름(§10.4) — `proposals.jsonl`의 `operator`는 `"R-1.playbook_patch"` 꼴이다.
OPERATOR_NAMES: Final[Mapping[OperatorId, str]] = MappingProxyType(
    {
        "M-1": "tier_add",
        "M-2": "timeout_tune",
        "M-3": "output_trim",
        "M-4": "threshold_shift",
        "M-5": "range_check_first",
        "M-6": "intent_anchor",
        "M-7": "msr_priority",
        "M-8": "sead_first",
        "M-9": "cadence_shift",
        "M-10": "max_orders_tune",
        "M-11": "approval_policy_tune",
        "R-1": "playbook_patch",
        "R-2": "prior_recalibrate",
        "R-3": "schema_repair",
        "R-4": "memory_prune",
        "R-5": "prompt_section_rebalance",
        "R-6": "rationale_discipline",
    }
)

#: 분류 → 겨냥 연산(설계 §10.3 "겨냥 연산" 열). 순서가 제안 순서다.
TARGETING: Final[Mapping[FailureClass, tuple[OperatorId, ...]]] = MappingProxyType(
    {
        "timeout_deadline": ("M-2", "R-2"),
        "timeout_adapter": ("R-2", "M-1"),
        "schema_drop": ("R-3", "M-3"),
        "reject_out_of_range": ("R-1", "M-5"),
        "reject_wrong_platform": ("R-1",),
        "reject_comm_severed": ("R-1",),
        "human_lock_clash": ("R-1",),
        "duplicate_fire": ("R-1",),
        "idle_no_orders": ("R-1", "M-6", "M-10"),
        "intent_drift": ("R-1", "M-6"),
        "msr_neglect": ("R-1", "M-7"),
        "air_waste": ("R-1", "M-8"),
        "tier_mismatch": ("R-2",),
        "credit_negative_cluster": ("R-1",),
        "operator_reject_repeat": ("R-1",),
        "approval_stale": ("M-11",),
        "rationale_unverified": ("R-6",),
    }
)

#: 거부 사유 → 실패 분류(§10.3의 `reject_*`·`human_lock_clash`·`duplicate_fire` 행).
REJECT_CLASS: Final[Mapping[str, FailureClass]] = MappingProxyType(
    {
        "OUT_OF_RANGE": "reject_out_of_range",
        "WRONG_PLATFORM": "reject_wrong_platform",
        "COMMS_SEVERED": "reject_comm_severed",
        "HUMAN_LOCK": "human_lock_clash",
        "DUPLICATE": "duplicate_fire",
    }
)

#: 플레이북 절(§7.3 L3 순서: AIR → SUPPLY → INTENT → FIRES). 분류가 절을 지목할 때 쓴다.
PLAYBOOK_SECTIONS: Final[tuple[str, ...]] = ("FIRES", "SUPPLY", "INTENT", "AIR")

#: 명령 종류 → 플레이북 절. 결정의 절 귀속에 쓴다(§10.3 `credit_negative_cluster`·
#: `operator_reject_repeat`). 신용 행에는 절이 없으므로 *그 결정이 낸 명령*으로 절을 정한다(추론).
SECTION_BY_ORDER_KIND: Final[Mapping[str, str]] = MappingProxyType(
    {
        "support_fire": "FIRES",
        "attack": "FIRES",
        "naval_gunfire": "FIRES",
        "sortie": "AIR",
        "resupply": "SUPPLY",
        "move": "INTENT",
        "defend": "INTENT",
        "hold": "INTENT",
        "withdraw": "INTENT",
        "recon": "INTENT",
        "jam": "INTENT",
    }
)
DEFAULT_SECTION: Final[str] = "INTENT"

#: 절 → 교정 문장을 다는 연산(§10.4 M-5~M-8).
SECTION_OPERATOR: Final[Mapping[str, OperatorId]] = MappingProxyType(
    {"FIRES": "M-5", "SUPPLY": "M-7", "INTENT": "M-6", "AIR": "M-8"}
)

#: 공병 부대 식별자 조각(`BLU-ENG-101`). 부대 ID 규격은 `{SIDE}-{KIND}-{nnn}`이다.
ENGINEER_UNIT_KIND: Final[str] = "ENG"
#: SEAD로 보는 명령 종류(§10.3 `air_waste`). 적 방공을 누르는 사격·재밍이다.
SEAD_ORDER_KINDS: Final[frozenset[str]] = frozenset({"jam", "support_fire"})

# ---------------------------------------------------------------------------
# 임계값 — 설계 §10.3 요약 규칙의 정수화(천분율 = milli, 배수는 정수 곱)
# ---------------------------------------------------------------------------

#: `decisions.TIMEOUT` 비율 ≥ 15%.
TIMEOUT_RATE_MILLI: Final[int] = 150
#: `ERROR`/`TIMEOUT`이 한 티어에 몰린 비율 ≥ 70%(최소 3건 — 1건은 잡음이다).
TIER_CONCENTRATION_MILLI: Final[int] = 700
TIER_CONCENTRATION_MIN: Final[int] = 3
#: `dropped/(accepted+dropped)` ≥ 10%.
SCHEMA_DROP_RATE_MILLI: Final[int] = 100
#: `by_reason.X`가 "상위"라고 말하려면 최소 3건이다.
REJECT_TOP_MIN: Final[int] = 3
#: 성공 관측 중 `issued==0` 비율 ≥ 20%.
IDLE_RATE_MILLI: Final[int] = 200
#: `intent_ref` 미기재 비율 ≥ 20%(통신 두절 구간 제외).
INTENT_MISSING_RATE_MILLI: Final[int] = 200
#: 보급로 차단 누적 ≥ 600틱 & 공병 명령 0.
MSR_SEVERED_TICKS: Final[int] = 600
#: `SORTIE_LOST` ≥ 3 & 선행 SEAD 0.
SORTIE_LOST_MIN: Final[int] = 3
SEAD_LEAD_TICKS: Final[int] = 300
#: `fast` 관측 중 지연이 사전 p95의 1.5배를 넘는 비율 ≥ 10%(최소 5건).
TIER_MISMATCH_RATE_MILLI: Final[int] = 100
TIER_MISMATCH_MIN_FAST: Final[int] = 5
#: 신용 음수 군집 — 같은 절 N≥8, 전체 평균 - 2 sigma 미만.
CREDIT_CLUSTER_MIN: Final[int] = 8
CREDIT_CLUSTER_SIGMA: Final[int] = 2
#: 같은 기각 사유 N≥5, 한 (절, 명령 종류) 쌍에 60% 이상 몰림.
OPERATOR_REPEAT_MIN: Final[int] = 5
OPERATOR_REPEAT_SHARE_MILLI: Final[int] = 600
#: 승인 만료율 ≥ 20% 또는 지연 p95 > cadence x 3.
APPROVAL_EXPIRY_RATE_MILLI: Final[int] = 200
APPROVAL_LATENCY_CADENCE: Final[int] = 3
#: `rationale_dropped / rationale_total` ≥ 15%.
RATIONALE_DROP_RATE_MILLI: Final[int] = 150
#: 늦은 결정의 신용이 제때 결정보다 200 milli 이상 나쁘면 cadence 상관으로 본다(M-9).
CADENCE_CREDIT_GAP_MILLI: Final[int] = 200
CADENCE_MIN_SAMPLES: Final[int] = 5
#: `deep_urgency` 사유 몫 ≥ 60%면 임계값이 낮다고 본다(M-4).
DEEP_URGENCY_SHARE_MILLI: Final[int] = 600
#: 프롬프트 절삭률 ≥ 10%면 배분 재조정 신호다(R-5).
TRIM_RATE_MILLI: Final[int] = 100

# ---------------------------------------------------------------------------
# 상한 — §7.1(프롬프트) · §10.4(연산별)
# ---------------------------------------------------------------------------

#: 절당 교정 문장 수 상한(§10.4 M-5~M-8 "절당 2개").
MAX_SECTION_PATCHES: Final[int] = 2
#: 세대당 텍스트 패치 수 상한(§10.4 R-1 "세대당 3패치").
MAX_GENERATION_PATCHES: Final[int] = 3
#: 한 패치가 절을 키울 수 있는 비율(+20%)과 **최소 여유**(설계 예시 문장 48토큰).
PATCH_GROWTH_MILLI: Final[int] = 200
PATCH_MIN_ROOM_TOKENS: Final[int] = 48
#: §10.4 R-1의 "섹션 상한 250"과 §7.1의 240 중 **엄한 쪽**이 이긴다(N-26 하드 상한).
PLAYBOOK_PATCH_CAP_TOKENS: Final[int] = min(SECTION_CAPS["playbook"], 250)
#: 기억 상한(§7.1 MEMORY 100, §10.4 R-4의 120 중 엄한 쪽).
MEMORY_CAP_TOKENS: Final[int] = min(SECTION_CAPS["memory"], 120)
#: cadence 프리셋(§10.4 M-9 "30↔50↔75").
CADENCE_PRESETS: Final[tuple[int, ...]] = (30, 50, 75)
#: `max_orders` 허용 범위(§10.4 M-10).
MAX_ORDERS_FLOOR: Final[int] = 6
MAX_ORDERS_CEIL: Final[int] = 12
#: 티어 수 상한(§10.4 M-1).
MAX_TIERS: Final[int] = 2
#: 출력 토큰 하한(§10.4 M-3).
MIN_OUTPUT_TOKENS: Final[int] = 200
#: 승인 타임아웃 허용 범위(§4.5·§10.4 M-11).
APPROVAL_TIMEOUT_FLOOR: Final[int] = 1
APPROVAL_TIMEOUT_CEIL: Final[int] = 1_200
#: 제안 행 스키마 이름.
PROPOSAL_SCHEMA: Final[str] = "reflection-v1"
#: 진단 표 스키마 이름(`metrics.json`·리포트가 어느 모양인지 알게).
FINDING_SCHEMA: Final[str] = "failure-finding-v1"

#: 진영별 투영 파일의 앞부분(§9.5·§12.1). 뒤에 `.{SIDE}.jsonl`이 붙는다.
PROJECTION_PREFIXES: Final[tuple[str, ...]] = ("credit", "coa", "orders", "events")
#: 자기 진영 행만 골라 쓰는 공유 파일(행에 `side`가 있다).
SHARED_FILES: Final[tuple[str, ...]] = ("routing.jsonl", "operator.jsonl")

#: 리플렉터가 **읽지 않는** 파일 — 테스트와 문서가 같은 목록을 쓴다.
FORBIDDEN_FILES: Final[tuple[str, ...]] = (
    "orders.jsonl",
    "events.jsonl",
    "metrics.json",
    "result.json",
    "manifest.json",
)


class IsolationError(RuntimeError):
    """진영 투영 밖의 파일을 읽으려 했다(I-6). 조용히 빈 결과를 돌려주지 않는다."""


def side_file_names(side: Side) -> tuple[str, ...]:
    """한 진영이 읽을 수 있는 파일 이름 전부(투영 4 + 공유 2)."""
    return tuple(f"{prefix}.{side}.jsonl" for prefix in PROJECTION_PREFIXES) + SHARED_FILES


# ---------------------------------------------------------------------------
# 입력 — 진영별 투영
# ---------------------------------------------------------------------------


class TraceSource(Protocol):
    """JSONL 행을 이름으로 돌려주는 것. 리플렉터는 이 인터페이스만 안다."""

    def read_jsonl(self, name: str) -> tuple[Mapping[str, Any], ...]: ...


class RunTraceSource:
    """`runs/{id}/` 위의 **투영 전용** 리더.

    화이트리스트에 없는 이름은 `IsolationError`다 — 전체 `orders.jsonl`·`events.jsonl`을
    "읽을 수 있으니 읽는다"로 흘리지 않는다(§9.5 경로 화이트리스트 테스트).
    """

    def __init__(self, root: Path | str, side: Side) -> None:
        self._root = Path(root)
        self._side = side
        self._allowed = frozenset(side_file_names(side))
        self._requested: list[str] = []

    @property
    def requested(self) -> tuple[str, ...]:
        """지금까지 요청한 이름(테스트가 격리를 확인하는 근거)."""
        return tuple(self._requested)

    def read_jsonl(self, name: str) -> tuple[Mapping[str, Any], ...]:
        self._requested.append(name)
        if name not in self._allowed:
            raise IsolationError(f"{name!r} is not a {self._side} projection")
        path = self._root / name
        if not path.is_file():
            return ()
        return _parse_jsonl(path.read_text(encoding="utf-8"))


class MemoryTraceSource:
    """이미 메모리에 있는 행 묶음(합성 트레이스·테스트·도구). 같은 화이트리스트를 지킨다."""

    def __init__(self, rows: Mapping[str, Sequence[Mapping[str, Any]]], side: Side) -> None:
        self._rows = {name: tuple(items) for name, items in rows.items()}
        self._side = side
        self._allowed = frozenset(side_file_names(side))
        self._requested: list[str] = []

    @property
    def requested(self) -> tuple[str, ...]:
        return tuple(self._requested)

    def read_jsonl(self, name: str) -> tuple[Mapping[str, Any], ...]:
        self._requested.append(name)
        if name not in self._allowed:
            raise IsolationError(f"{name!r} is not a {self._side} projection")
        return self._rows.get(name, ())


def _parse_jsonl(text: str) -> tuple[Mapping[str, Any], ...]:
    rows: list[Mapping[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        payload = json.loads(stripped)
        if isinstance(payload, dict):
            rows.append(payload)
    return tuple(rows)


@dataclass(frozen=True)
class SideTrace:
    """한 진영의 리플렉터 입력 묶음. **행은 이미 자기 진영 것만** 걸러져 있다."""

    match_id: str
    side: Side
    credit: tuple[Mapping[str, Any], ...] = ()
    coa: tuple[Mapping[str, Any], ...] = ()
    orders: tuple[Mapping[str, Any], ...] = ()
    events: tuple[Mapping[str, Any], ...] = ()
    routing: tuple[Mapping[str, Any], ...] = ()
    operator: tuple[Mapping[str, Any], ...] = ()
    cadence_ticks: int = 50
    seeds: tuple[int, ...] = ()

    @property
    def last_tick(self) -> int:
        ticks = [
            _int(row, "tick")
            for rows in (self.credit, self.coa, self.orders, self.events, self.routing)
            for row in rows
            if "tick" in row
        ]
        return max(ticks) if ticks else 0

    @property
    def decisions(self) -> int:
        return len(self.credit)

    def rows_by_decision(self) -> Mapping[int, tuple[Mapping[str, Any], ...]]:
        """`decision_seq` → 그 결정이 낸 명령 행(`orders.{SIDE}.jsonl`)."""
        grouped: dict[int, list[Mapping[str, Any]]] = {}
        for row in self.orders:
            seq = _opt_int(row, "decision_seq")
            if seq is None:
                continue
            grouped.setdefault(seq, []).append(row)
        return {seq: tuple(items) for seq, items in sorted(grouped.items())}

    def section_of(
        self, decision_seq: int, by_decision: Mapping[int, Sequence[Mapping[str, Any]]]
    ) -> str:
        """결정 → 플레이북 절.

        신용 행에는 절 이름이 없으므로 **그 결정이 낸 명령의 종류**로 절을 정한다(다수결, 동률이면
        `PLAYBOOK_SECTIONS` 순서). 이것은 추론이며, `failure_class` 근거 행에 절 이름을 붙이는
        용도로만 쓴다 — 번들 텍스트를 읽어 추정하지는 않는다.
        """
        counts: dict[str, int] = {}
        for row in by_decision.get(decision_seq, ()):
            kind = _str(_mapping(row, "order"), "kind")
            section = SECTION_BY_ORDER_KIND.get(kind, DEFAULT_SECTION)
            counts[section] = counts.get(section, 0) + 1
        if not counts:
            return DEFAULT_SECTION
        return min(counts, key=lambda name: (-counts[name], PLAYBOOK_SECTIONS.index(name)))


def load_side_trace(
    source: TraceSource,
    side: Side,
    *,
    match_id: str = "",
    cadence_ticks: int = 50,
    seeds: Sequence[int] = (),
) -> SideTrace:
    """투영 파일 → `SideTrace`. 요청 이름은 **자기 진영 화이트리스트뿐**이다(I-6)."""
    credit = source.read_jsonl(f"credit.{side}.jsonl")
    coa = source.read_jsonl(f"coa.{side}.jsonl")
    orders = source.read_jsonl(f"orders.{side}.jsonl")
    events = source.read_jsonl(f"events.{side}.jsonl")
    routing = _only_side(source.read_jsonl("routing.jsonl"), side)
    operator = _only_side(source.read_jsonl("operator.jsonl"), side)
    resolved = match_id or (_str(credit[0], "match_id") if credit else "")
    return SideTrace(
        match_id=resolved,
        side=side,
        credit=tuple(sorted(credit, key=lambda row: _int(row, "decision_seq"))),
        coa=tuple(sorted(coa, key=lambda row: (_int(row, "tick"), _int(row, "decision_seq")))),
        orders=tuple(sorted(orders, key=lambda row: (_int(row, "tick"), _str(row, "order_id")))),
        events=tuple(sorted(events, key=lambda row: (_int(row, "tick"), _str(row, "event_id")))),
        routing=tuple(sorted(routing, key=lambda row: _int(row, "decision_seq"))),
        operator=tuple(sorted(operator, key=lambda row: _int(row, "seq"))),
        cadence_ticks=cadence_ticks,
        seeds=tuple(sorted(seeds)),
    )


def _only_side(rows: Iterable[Mapping[str, Any]], side: Side) -> tuple[Mapping[str, Any], ...]:
    """공유 파일에서 자기 진영 행만 남긴다. `side`가 없는 행은 버린다(누수 방지)."""
    return tuple(row for row in rows if row.get("side") == side)


# ---------------------------------------------------------------------------
# 행 접근자 — 형 변환은 여기 한 곳에서만(N-6: 판정은 정수)
# ---------------------------------------------------------------------------


def _int(row: Mapping[str, Any], key: str, default: int = 0) -> int:
    value = row.get(key, default)
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _opt_int(row: Mapping[str, Any], key: str) -> int | None:
    value = row.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _str(row: Mapping[str, Any], key: str, default: str = "") -> str:
    value = row.get(key, default)
    return value if isinstance(value, str) else default


def _mapping(row: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = row.get(key)
    return value if isinstance(value, dict) else {}


def _seq_of(row: Mapping[str, Any]) -> int:
    return _int(row, "decision_seq")


def _credit_index(trace: SideTrace) -> dict[int, int]:
    """`decision_seq` → `credit_milli`. 근거·평균 계산에 쓴다(§9.7)."""
    return {_seq_of(row): _int(row, "credit_milli") for row in trace.credit}


def _mean_milli(values: Sequence[int]) -> int | None:
    return sum(values) // len(values) if values else None


def _ratio_milli(numerator: int, denominator: int) -> int:
    return 0 if denominator <= 0 else numerator * 1000 // denominator


def _sigma_milli(values: Sequence[int]) -> int:
    """정수 표준편차 — 분산을 정수로 접고 `isqrt`(부동소수점 금지)."""
    if len(values) < 2:
        return 0
    mean = sum(values) // len(values)
    variance = sum((value - mean) * (value - mean) for value in values) // len(values)
    return math.isqrt(variance)


def _unit_kind(unit_id: str) -> str:
    parts = unit_id.split("-")
    return parts[1] if len(parts) >= 3 else ""


def _intervals(
    events: Sequence[Mapping[str, Any]], start_kind: str, end_kind: str, last_tick: int
) -> tuple[tuple[int, int], ...]:
    """사건 쌍 → 구간. 열린 채 끝나면 `last_tick`에서 닫는다(절단을 숨기지 않는다)."""
    out: list[tuple[int, int]] = []
    opened: int | None = None
    for row in events:
        kind = _str(row, "kind")
        tick = _int(row, "tick")
        if kind == start_kind and opened is None:
            opened = tick
        elif kind == end_kind and opened is not None:
            out.append((opened, tick))
            opened = None
    if opened is not None:
        out.append((opened, last_tick))
    return tuple(out)


def _ticks_in(intervals: Sequence[tuple[int, int]]) -> int:
    return sum(max(0, end - start) for start, end in intervals)


def _within(intervals: Sequence[tuple[int, int]], tick: int) -> bool:
    return any(start <= tick < end for start, end in intervals)


# ---------------------------------------------------------------------------
# 진단 — 분류 17종 (설계 §10.3)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    """분류 1건. `measure`/`threshold`는 사람이 읽는 판정 근거이고 값은 전부 정수다."""

    failure_class: FailureClass
    rule: str
    measure: int
    threshold: int
    denominator: int
    decisions: tuple[int, ...]
    mean_credit_milli: int | None
    section: str | None = None
    sample: tuple[Mapping[str, Any], ...] = ()

    @property
    def samples(self) -> int:
        return len(self.decisions)

    @property
    def learnable(self) -> bool:
        """§9.7 — `mean_credit < 0`이고 표본 N≥5일 때만 학습 대상으로 올린다."""
        return (
            self.mean_credit_milli is not None and self.mean_credit_milli < 0 and self.samples >= 5
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": FINDING_SCHEMA,
            "failure_class": self.failure_class,
            "rule": self.rule,
            "measure": self.measure,
            "threshold": self.threshold,
            "denominator": self.denominator,
            "samples": self.samples,
            "mean_credit_milli": self.mean_credit_milli,
            "learnable": self.learnable,
            "section": self.section,
            "decisions": list(self.decisions),
        }


def _finding(
    failure_class: FailureClass,
    *,
    rule: str,
    measure: int,
    threshold: int,
    denominator: int,
    decisions: Iterable[int],
    credit: Mapping[int, int],
    section: str | None = None,
    sample: Iterable[Mapping[str, Any]] = (),
) -> Finding:
    seqs = tuple(sorted({seq for seq in decisions}))
    values = [credit[seq] for seq in seqs if seq in credit]
    return Finding(
        failure_class=failure_class,
        rule=rule,
        measure=measure,
        threshold=threshold,
        denominator=denominator,
        decisions=seqs,
        mean_credit_milli=_mean_milli(values),
        section=section,
        sample=tuple(sample),
    )


def _rule_timeout_deadline(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    rows = trace.credit
    if not rows:
        return None
    timed_out = [row for row in rows if _str(row, "status") == "TIMEOUT"]
    ratio = _ratio_milli(len(timed_out), len(rows))
    late_plan = [row for row in trace.routing if _int(row, "deadline_margin_ms", 1) < 0]
    if ratio < TIMEOUT_RATE_MILLI or not late_plan:
        return None
    return _finding(
        "timeout_deadline",
        rule="decisions.TIMEOUT 비율 ≥ 15% 이고 deadline_margin_ms < 0 행이 있다",
        measure=ratio,
        threshold=TIMEOUT_RATE_MILLI,
        denominator=len(rows),
        decisions=[_seq_of(row) for row in timed_out],
        credit=credit,
        sample=late_plan[:3],
    )


def _rule_timeout_adapter(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    failures = [row for row in trace.credit if _str(row, "status") in {"ERROR", "TIMEOUT"}]
    if not failures:
        return None
    by_tier: dict[str, list[int]] = {}
    for row in failures:
        by_tier.setdefault(_str(row, "tier", "fixed"), []).append(_seq_of(row))
    tier = min(by_tier, key=lambda name: (-len(by_tier[name]), name))
    share = _ratio_milli(len(by_tier[tier]), len(failures))
    if share < TIER_CONCENTRATION_MILLI or len(by_tier[tier]) < TIER_CONCENTRATION_MIN:
        return None
    return _finding(
        "timeout_adapter",
        rule="ERROR/TIMEOUT이 한 티어에 70% 이상 몰린다",
        measure=share,
        threshold=TIER_CONCENTRATION_MILLI,
        denominator=len(failures),
        decisions=by_tier[tier],
        credit=credit,
    )


def _rule_schema_drop(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    accepted = sum(_int(row, "accepted") for row in trace.routing)
    dropped = sum(_int(row, "dropped") for row in trace.routing)
    ratio = _ratio_milli(dropped, accepted + dropped)
    if ratio < SCHEMA_DROP_RATE_MILLI:
        return None
    return _finding(
        "schema_drop",
        rule="dropped/(accepted+dropped) ≥ 10%",
        measure=ratio,
        threshold=SCHEMA_DROP_RATE_MILLI,
        denominator=accepted + dropped,
        decisions=[_seq_of(row) for row in trace.routing if _int(row, "dropped") > 0],
        credit=credit,
    )


def _reject_counts(trace: SideTrace) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in trace.credit:
        for reason, value in _mapping(row, "rejected_by_reason").items():
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                counts[reason] = counts.get(reason, 0) + value
    return counts


def _rule_reject(trace: SideTrace, credit: Mapping[int, int], reason: str) -> Finding | None:
    """`by_reason.X`가 상위(최다)이고 3건 이상이면 그 분류다(§10.3 `reject_*` 행)."""
    counts = _reject_counts(trace)
    value = counts.get(reason, 0)
    if value < REJECT_TOP_MIN:
        return None
    top = max(sorted(counts), key=lambda name: counts[name])
    if top != reason:
        return None
    decisions = [
        _seq_of(row)
        for row in trace.credit
        if _int(_mapping(row, "rejected_by_reason"), reason) > 0
    ]
    total_rejected = sum(counts.values())
    return _finding(
        REJECT_CLASS[reason],
        rule=f"by_reason.{reason}가 거부 사유 중 최다이고 {REJECT_TOP_MIN}건 이상",
        measure=value,
        threshold=REJECT_TOP_MIN,
        denominator=total_rejected,
        decisions=decisions,
        credit=credit,
        sample=[row for row in trace.orders if _str(row, "reason") == reason][:3],
    )


def _rule_idle_no_orders(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    observed = [row for row in trace.credit if _str(row, "status") == "OK"]
    if not observed:
        return None
    idle = [row for row in observed if _int(row, "issued") == 0]
    ratio = _ratio_milli(len(idle), len(observed))
    if ratio < IDLE_RATE_MILLI:
        return None
    return _finding(
        "idle_no_orders",
        rule="성공 관측 중 issued==0 비율 ≥ 20%",
        measure=ratio,
        threshold=IDLE_RATE_MILLI,
        denominator=len(observed),
        decisions=[_seq_of(row) for row in idle],
        credit=credit,
        section="INTENT",
    )


def _intent_missing(row: Mapping[str, Any]) -> bool:
    """COA가 의도를 어디에 붙였는가(§10.3 `intent_ref` 미기재).

    `intent.priorities`(`obj:`·`msr:` 참조)가 비었고, `obj`·`msr` 종류의 근거도 없으면
    "이 판단이 무엇을 위한 것인지"가 봉투 안에 없다고 본다.
    """
    intent = _mapping(row, "intent")
    priorities = intent.get("priorities")
    if isinstance(priorities, list) and priorities:
        return False
    for item in row.get("rationale", []) if isinstance(row.get("rationale"), list) else []:
        if isinstance(item, dict) and item.get("kind") in {"obj", "msr"}:
            return False
    return True


def _rule_intent_drift(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    if not trace.coa:
        return None
    severed = _intervals(
        [row for row in trace.events if row.get("side") in (trace.side, None)],
        "COMMS_SEVERED",
        "COMMS_RESTORED",
        trace.last_tick,
    )
    judged = [row for row in trace.coa if not _within(severed, _int(row, "tick"))]
    if not judged:
        return None
    missing = [row for row in judged if _intent_missing(row)]
    ratio = _ratio_milli(len(missing), len(judged))
    if ratio < INTENT_MISSING_RATE_MILLI:
        return None
    return _finding(
        "intent_drift",
        rule="intent_ref(priorities·obj/msr 근거) 미기재 ≥ 20% (통신 두절 구간 제외)",
        measure=ratio,
        threshold=INTENT_MISSING_RATE_MILLI,
        denominator=len(judged),
        decisions=[_seq_of(row) for row in missing],
        credit=credit,
        section="INTENT",
        sample=missing[:3],
    )


def _rule_msr_neglect(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    severed = _ticks_in(
        _intervals(trace.events, "MSR_INTERDICTED", "MSR_RESTORED", trace.last_tick)
    )
    if severed < MSR_SEVERED_TICKS:
        return None
    engineer_orders = [
        row
        for row in trace.orders
        if _unit_kind(_str(_mapping(row, "order"), "unit_id")) == ENGINEER_UNIT_KIND
    ]
    if engineer_orders:
        return None
    return _finding(
        "msr_neglect",
        rule="보급로 차단 누적 ≥ 600틱 & 공병 명령 0",
        measure=severed,
        threshold=MSR_SEVERED_TICKS,
        denominator=trace.last_tick,
        decisions=[],
        credit=credit,
        section="SUPPLY",
        sample=[row for row in trace.events if _str(row, "kind") == "MSR_INTERDICTED"][:3],
    )


def _rule_air_waste(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    lost = [row for row in trace.events if _str(row, "kind") == "SORTIE_LOST"]
    if len(lost) < SORTIE_LOST_MIN:
        return None
    first_loss = min(_int(row, "tick") for row in lost)
    sead = [
        row
        for row in trace.orders
        if _str(_mapping(row, "order"), "kind") in SEAD_ORDER_KINDS
        and _int(row, "tick") < first_loss
        and _int(row, "tick") >= first_loss - SEAD_LEAD_TICKS
    ]
    if sead:
        return None
    sortie_decisions = [
        _seq_of(row) for row in trace.orders if _str(_mapping(row, "order"), "kind") == "sortie"
    ]
    return _finding(
        "air_waste",
        rule="SORTIE_LOST ≥ 3 & 손실 300틱 전 SEAD(재밍·제압사격) 0",
        measure=len(lost),
        threshold=SORTIE_LOST_MIN,
        denominator=len(lost),
        decisions=sortie_decisions,
        credit=credit,
        section="AIR",
        sample=lost[:3],
    )


def _rule_tier_mismatch(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    fast = [row for row in trace.routing if _str(row, "chosen_tier") == "fast"]
    if len(fast) < TIER_MISMATCH_MIN_FAST:
        return None
    over = [
        row
        for row in fast
        if _int(row, "adapter_latency_ms") * 2 > max(0, _int(row, "prior_p95_ms")) * 3
    ]
    ratio = _ratio_milli(len(over), len(fast))
    if ratio < TIER_MISMATCH_RATE_MILLI:
        return None
    return _finding(
        "tier_mismatch",
        rule="fast 관측 중 지연 > 사전 p95 x1.5 가 10% 이상",
        measure=ratio,
        threshold=TIER_MISMATCH_RATE_MILLI,
        denominator=len(fast),
        decisions=[_seq_of(row) for row in over],
        credit=credit,
    )


def _rule_credit_negative_cluster(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    eligible = [
        row
        for row in trace.credit
        if _int(row, "tick") >= 300
        and not (row.get("truncated_short") is True or row.get("truncated_long") is True)
    ]
    if not eligible:
        return None
    overall = _mean_milli([_int(row, "credit_milli") for row in eligible])
    if overall is None:
        return None
    sigma = _sigma_milli([_int(row, "credit_milli") for row in eligible])
    by_decision = trace.rows_by_decision()
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for row in eligible:
        section = trace.section_of(_seq_of(row), by_decision)
        groups.setdefault(section, []).append(row)
    candidates: list[tuple[int, str, list[Mapping[str, Any]]]] = []
    for section in sorted(groups):
        rows = groups[section]
        if len(rows) < CREDIT_CLUSTER_MIN:
            continue
        mean = _mean_milli([_int(row, "credit_milli") for row in rows])
        if mean is None:
            continue
        if mean < overall - CREDIT_CLUSTER_SIGMA * sigma:
            candidates.append((mean, section, rows))
    if not candidates:
        return None
    mean, section, rows = min(candidates, key=lambda item: (item[0], item[1]))
    return _finding(
        "credit_negative_cluster",
        rule="같은 절 결정의 신용 평균 < 전체 평균 - 2 sigma (N≥8)",
        measure=mean,
        threshold=overall - CREDIT_CLUSTER_SIGMA * sigma,
        denominator=len(rows),
        decisions=[_seq_of(row) for row in rows],
        credit=credit,
        section=section,
    )


def _rule_operator_reject_repeat(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    rejects = [row for row in trace.operator if _str(row, "event") == "rejected"]
    if not rejects:
        return None
    coa_index = {_str(row, "coa_id"): row for row in trace.coa}
    by_reason: dict[str, list[Mapping[str, Any]]] = {}
    for row in rejects:
        by_reason.setdefault(_str(row, "reject_reason", "other"), []).append(row)
    reason = min(by_reason, key=lambda name: (-len(by_reason[name]), name))
    reason_rows = by_reason[reason]
    if len(reason_rows) < OPERATOR_REPEAT_MIN:
        return None
    buckets: dict[tuple[str, str], list[int]] = {}
    for row in reason_rows:
        coa = coa_index.get(_str(row, "coa_id"))
        if coa is None:
            continue
        kind = ""
        actions = coa.get("actions")
        index = _int(row, "action_index", -1)
        if isinstance(actions, list) and 0 <= index < len(actions):
            action = actions[index]
            if isinstance(action, dict):
                kind = _str(action, "kind")
        #: 기각된 **그 항**의 명령 종류로 절을 정한다 — 기각은 항 단위이고(§4.4),
        #: 그 항이 어느 절의 교리에서 나왔는지가 교정 대상이다.
        section = SECTION_BY_ORDER_KIND.get(kind, DEFAULT_SECTION)
        buckets.setdefault((section, kind), []).append(_int(coa, "decision_seq"))
    if not buckets:
        return None
    section, kind = min(buckets, key=lambda key: (-len(buckets[key]), key))
    group = buckets[(section, kind)]
    share = _ratio_milli(len(group), len(reason_rows))
    if share < OPERATOR_REPEAT_SHARE_MILLI:
        return None
    return _finding(
        "operator_reject_repeat",
        rule="같은 기각 사유 N≥5 이고 한 절·명령 종류 쌍에 60% 이상 몰린다",
        measure=share,
        threshold=OPERATOR_REPEAT_SHARE_MILLI,
        denominator=len(reason_rows),
        decisions=group,
        credit=credit,
        section=section,
        sample=reason_rows[:3],
    )


def _approval_rows(trace: SideTrace) -> tuple[list[int], int, list[int]]:
    """보류 수, 만료 수, 종결 행의 지연(틱)."""
    held = [row for row in trace.operator if _str(row, "event") == "held"]
    expired = [row for row in trace.operator if _str(row, "event") == "expired"]
    latency = [
        _int(row, "latency_ticks")
        for row in trace.operator
        if _str(row, "event") in {"approved", "modified", "rejected", "expired"}
    ]
    return [1] * len(held), len(expired), latency


def _rule_approval_stale(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    held, expired, latency = _approval_rows(trace)
    if not held and not latency:
        return None
    expiry = _ratio_milli(expired, len(held))
    p95 = percentile_int(latency, 95) if latency else 0
    cadence_budget = trace.cadence_ticks * APPROVAL_LATENCY_CADENCE
    if expiry < APPROVAL_EXPIRY_RATE_MILLI and p95 <= cadence_budget:
        return None
    rejected_coas = {_str(row, "coa_id") for row in trace.operator if row.get("coa_id")}
    decisions = sorted(
        {_int(row, "decision_seq") for row in trace.coa if _str(row, "coa_id") in rejected_coas}
    )
    return _finding(
        "approval_stale",
        rule="승인 만료율 ≥ 20% 또는 승인 지연 p95 > cadence x3",
        measure=max(expiry, p95 * 1000 // max(1, cadence_budget)),
        threshold=APPROVAL_EXPIRY_RATE_MILLI,
        denominator=len(held),
        decisions=decisions,
        credit=credit,
        sample=[row for row in trace.operator if _str(row, "event") in {"held", "expired"}][:3],
    )


def _rule_rationale_unverified(trace: SideTrace, credit: Mapping[int, int]) -> Finding | None:
    if not trace.coa:
        return None
    dropped = 0
    total = 0
    for row in trace.coa:
        verdict = _mapping(row, "verdict")
        dropped_items = verdict.get("dropped_rationale")
        dropped += len(dropped_items) if isinstance(dropped_items, list) else 0
        rationale = row.get("rationale")
        total += len(rationale) if isinstance(rationale, list) else 0
        total += len(dropped_items) if isinstance(dropped_items, list) else 0
    ratio = _ratio_milli(dropped, total)
    if ratio < RATIONALE_DROP_RATE_MILLI:
        return None
    offending = [
        _seq_of(row)
        for row in trace.coa
        if isinstance(_mapping(row, "verdict").get("dropped_rationale"), list)
        and _mapping(row, "verdict").get("dropped_rationale")
    ]
    return _finding(
        "rationale_unverified",
        rule="rationale_dropped/rationale_total ≥ 15%",
        measure=ratio,
        threshold=RATIONALE_DROP_RATE_MILLI,
        denominator=total,
        decisions=offending,
        credit=credit,
        section="FIRES",
    )


#: 분류 규칙 표 — 순서가 `FAILURE_CLASSES`와 같다(출력·근거 순서 고정).
_RULES: Final[Mapping[FailureClass, Callable[[SideTrace, Mapping[int, int]], Finding | None]]] = (
    MappingProxyType(
        {
            "timeout_deadline": _rule_timeout_deadline,
            "timeout_adapter": _rule_timeout_adapter,
            "schema_drop": _rule_schema_drop,
            "reject_out_of_range": lambda trace, credit: _rule_reject(
                trace, credit, "OUT_OF_RANGE"
            ),
            "reject_wrong_platform": lambda trace, credit: _rule_reject(
                trace, credit, "WRONG_PLATFORM"
            ),
            "reject_comm_severed": lambda trace, credit: _rule_reject(
                trace, credit, "COMMS_SEVERED"
            ),
            "human_lock_clash": lambda trace, credit: _rule_reject(trace, credit, "HUMAN_LOCK"),
            "duplicate_fire": lambda trace, credit: _rule_reject(trace, credit, "DUPLICATE"),
            "idle_no_orders": _rule_idle_no_orders,
            "intent_drift": _rule_intent_drift,
            "msr_neglect": _rule_msr_neglect,
            "air_waste": _rule_air_waste,
            "tier_mismatch": _rule_tier_mismatch,
            "credit_negative_cluster": _rule_credit_negative_cluster,
            "operator_reject_repeat": _rule_operator_reject_repeat,
            "approval_stale": _rule_approval_stale,
            "rationale_unverified": _rule_rationale_unverified,
        }
    )
)


def diagnose(trace: SideTrace) -> tuple[Finding, ...]:
    """트레이스 → 분류 목록. `FAILURE_CLASSES` 순서이고, 걸리지 않은 분류는 나오지 않는다."""
    credit = _credit_index(trace)
    findings: list[Finding] = []
    for failure_class in FAILURE_CLASSES:
        finding = _RULES[failure_class](trace, credit)
        if finding is not None:
            findings.append(finding)
    return tuple(findings)


# ---------------------------------------------------------------------------
# 제안 — 상한 강제 (설계 §10.4·§10.5)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BundleContext:
    """제안이 검사할 **현재 번들·하네스 상태**. 여기 없는 값은 제안이 만지지 않는다.

    상한 검사는 이 상태와 제안이 더하려는 값만으로 결정된다 — 파일을 읽어 추정하지 않는다.
    """

    bundle_id: str = "blue-anvil"
    generation: int = 0
    cadence_ticks: int = 50
    seat_deadline_ms: int = 2_000
    tiers: tuple[str, ...] = ("fast",)
    tier_timeout_ms: Mapping[str, int] = field(
        default_factory=lambda: {"fast": 1_800, "deep": 1_800}
    )
    max_output_tokens: int = 800
    deep_urgency: int = 3
    min_margin_ms: int = 400
    #: 라우터 안전 마진(ms) — R-2 재보정의 상한을 정한다(#20).
    safety_ms: int = 250
    max_orders: int = 8
    approval_policy: ApprovalPolicy = "A-2"
    approval_timeout_ticks: int = 60
    approval_triggers: tuple[str, ...] = ("sortie_commit", "ew_jamming")
    prior_p95_ms: Mapping[str, int] = field(default_factory=lambda: {"fast": 300, "deep": 900})
    sections: Mapping[str, int] = field(
        default_factory=lambda: {
            "system": 676,
            "scenario": 45,
            "ontology": 163,
            "playbook": 120,
            "memory": 0,
            "snapshot": 0,
        }
    )
    memory_lines: tuple[str, ...] = ()
    patches_applied: Mapping[str, int] = field(default_factory=dict)
    patches_total: int = 0
    shifts_used: Mapping[str, int] = field(default_factory=dict)
    schema_retry_used: bool = False
    prior_recalibrated: bool = False


@dataclass(frozen=True)
class _Ticket:
    """연산 하나에 넘기는 재료. 찾은 분류(없을 수 있다) + 트레이스 + 번들 상태."""

    operator: OperatorId
    trace: SideTrace
    context: BundleContext
    credit: Mapping[int, int]
    finding: Finding | None = None
    section: str | None = None


#: 절별 교정 문장(§10.4 M-5~M-8·R-1). 프롬프트는 영어다(D-8).
SECTION_SENTENCES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "FIRES": (
            "Check capability range from the ONTOLOGY block before every support_fire; "
            "8 sectors is the howitzer limit."
        ),
        "SUPPLY": (
            "Move engineers onto the interdicted MSR before any resupply; repair comes first."
        ),
        "INTENT": ("Keep intent_ref in every COA: name the objective or MSR this action serves."),
        "AIR": ("Run SEAD (jam or counter-battery) before committing sorties into air defense."),
    }
)

#: 분류별 기대 효과(§10.5 `expected`). 지표 이름과 방향만 적는다 — 수치 약속이 아니다.
EXPECTED_EFFECT: Final[Mapping[FailureClass, tuple[str, str]]] = MappingProxyType(
    {
        "timeout_deadline": ("decision_timeout_rate", "down"),
        "timeout_adapter": ("timeout_by_tier", "down"),
        "schema_drop": ("dropped_by_adapter", "down"),
        "reject_out_of_range": ("reject_per_100_orders", "down"),
        "reject_wrong_platform": ("reject_per_100_orders", "down"),
        "reject_comm_severed": ("reject_per_100_orders", "down"),
        "human_lock_clash": ("human_lock_clashes", "down"),
        "duplicate_fire": ("duplicate_orders", "down"),
        "idle_no_orders": ("idle_decision_rate", "down"),
        "intent_drift": ("intent_ref_missing_rate", "down"),
        "msr_neglect": ("msr_severed_ticks", "down"),
        "air_waste": ("sorties_lost", "down"),
        "tier_mismatch": ("deadline_margin_ms", "up"),
        "credit_negative_cluster": ("credit_mean_milli", "up"),
        "operator_reject_repeat": ("operator_reject_rate", "down"),
        "approval_stale": ("approval_expiry_rate", "down"),
        "rationale_unverified": ("rationale_dropped", "down"),
    }
)


def _bottom_decisions(
    trace: SideTrace, credit: Mapping[int, int], seqs: Sequence[int]
) -> list[dict[str, Any]]:
    """근거는 **신용 하위 5건**(§9.7) — 결정 번호·틱·신용·사유를 그대로 싣는다."""
    reasons: dict[int, list[str]] = {}
    for row in trace.credit:
        rejected = _mapping(row, "rejected_by_reason")
        if rejected:
            reasons[_seq_of(row)] = sorted(name for name, value in rejected.items() if value)
    ordered = sorted((seq for seq in seqs if seq in credit), key=lambda seq: (credit[seq], seq))[:5]
    return [
        {
            "decision_seq": seq,
            "tick": next((_int(row, "tick") for row in trace.credit if _seq_of(row) == seq), 0),
            "credit_milli": credit[seq],
            "reason": ",".join(reasons.get(seq, ())) or None,
        }
        for seq in ordered
    ]


def _evidence(ticket: _Ticket) -> dict[str, Any]:
    finding = ticket.finding
    seqs = () if finding is None else finding.decisions
    credit_values = [ticket.credit[seq] for seq in seqs if seq in ticket.credit]
    sample = [] if finding is None else [dict(row) for row in finding.sample[:3]]
    return {
        "rows": len(seqs),
        "of_orders": len(ticket.trace.orders),
        "decisions": _bottom_decisions(ticket.trace, ticket.credit, seqs),
        "mean_credit_milli": _mean_milli(credit_values),
        "sample": sample,
        "seeds": list(ticket.trace.seeds),
        "learnable": False if finding is None else finding.learnable,
    }


def _caps_check(ticket: _Ticket, section: str, tokens_added: int) -> dict[str, Any] | None:
    """프롬프트 절 상한 검사(§7.1·§10.4). 하나라도 넘으면 `None` — 제안을 만들지 않는다."""
    context = ticket.context
    bucket = "playbook" if section in PLAYBOOK_SECTIONS else section
    current = context.sections.get(bucket, 0)
    after = current + tokens_added
    cap = SECTION_CAPS[bucket] if bucket != "playbook" else PLAYBOOK_PATCH_CAP_TOKENS
    patches_in_section = context.patches_applied.get(section, 0) + 1
    patches_total = context.patches_total + 1
    total_after = sum(context.sections.values()) + tokens_added
    if after > cap:
        return None
    if patches_in_section > MAX_SECTION_PATCHES:
        return None
    if patches_total > MAX_GENERATION_PATCHES:
        return None
    if current > 0 and tokens_added * 1000 > max(
        current * PATCH_GROWTH_MILLI, PATCH_MIN_ROOM_TOKENS * 1000
    ):
        return None
    if total_after > PROMPT_CAP_TOKENS:
        return None
    return {
        "section": section,
        "tokens_before": current,
        "tokens_added": tokens_added,
        "section_tokens_after": after,
        "section_cap": cap,
        "patches_in_section": patches_in_section,
        "patches_total": patches_total,
        "total_tokens_after": total_after,
        "total_cap": PROMPT_CAP_TOKENS,
    }


def _proposal(
    ticket: _Ticket,
    *,
    patch: Mapping[str, Any],
    caps_check: Mapping[str, Any],
    expected: Mapping[str, str],
) -> dict[str, Any]:
    """제안 1건(§10.5 형식). `proposal_id`는 제안 목록을 만들 때 순서대로 붙인다."""
    finding = ticket.finding
    operator_name = OPERATOR_NAMES[ticket.operator]
    return {
        "schema": PROPOSAL_SCHEMA,
        "proposal_id": "",
        "bundle_id": ticket.context.bundle_id,
        "from_generation": ticket.context.generation,
        "operator": f"{ticket.operator}.{operator_name}",
        "failure_class": None if finding is None else finding.failure_class,
        "section": ticket.section,
        "evidence": _evidence(ticket),
        "patch": dict(patch),
        "caps_check": dict(caps_check),
        "expected": dict(expected),
        "status": "proposed",
    }


def _expected(ticket: _Ticket, default_metric: str, direction: str) -> dict[str, str]:
    if ticket.finding is None:
        return {default_metric: direction}
    metric, effect = EXPECTED_EFFECT[ticket.finding.failure_class]
    return {metric: effect}


def _section_patch(
    ticket: _Ticket, section: str, text: str, *, op: str = "append"
) -> dict[str, Any] | None:
    """플레이북·SYSTEM 절에 문장 1개(§10.4 M-5~M-8·R-1·R-6). 상한 검사가 먼저다."""
    caps = _caps_check(ticket, section, estimate_tokens(text))
    if caps is None:
        return None
    target = "bundle.toml" if section in PLAYBOOK_SECTIONS else "prompt.toml"
    return _proposal(
        ticket,
        patch={"target": target, "section": section, "op": op, "text": text},
        caps_check=caps,
        expected=_expected(ticket, "playbook_patch_tokens", "down"),
    )


def _op_m1(ticket: _Ticket) -> dict[str, Any] | None:
    """M-1 `tier_add` — 타임아웃이 한 티어에 몰리면 두 번째 티어를 연다. 상한 티어 ≤ 2."""
    context = ticket.context
    if len(context.tiers) >= MAX_TIERS or "deep" in context.tiers:
        return None
    tiers = (*context.tiers, "deep")
    return _proposal(
        ticket,
        patch={"target": "bundle.toml", "section": "tiers", "op": "append", "text": "deep"},
        caps_check={
            "tiers_before": list(context.tiers),
            "tiers_after": list(tiers),
            "tier_cap": MAX_TIERS,
        },
        expected=_expected(ticket, "timeout_by_tier", "down"),
    )


def _op_m2(ticket: _Ticket) -> dict[str, Any] | None:
    """M-2 `timeout_tune` — 티어 timeout ±20%(100 ms 단위), 좌석 데드라인 이하."""
    context = ticket.context
    tier = context.tiers[0] if context.tiers else "fast"
    current = context.tier_timeout_ms.get(tier, context.seat_deadline_ms)
    proposal_ms = current + current * 20 // 100
    rounded = (proposal_ms + 50) // 100 * 100
    after = min(rounded, context.seat_deadline_ms)
    if after <= current or after <= 0:
        return None
    return _proposal(
        ticket,
        patch={
            "target": "bundle.toml",
            "section": f"tiers.{tier}",
            "op": "set",
            "key": "timeout_ms",
            "value": after,
        },
        caps_check={
            "timeout_before": current,
            "timeout_after": after,
            "seat_deadline_ms": context.seat_deadline_ms,
        },
        expected=_expected(ticket, "decision_timeout_rate", "down"),
    )


def _op_m3(ticket: _Ticket) -> dict[str, Any] | None:
    """M-3 `output_trim` — `max_output_tokens` -100, 하한 200."""
    context = ticket.context
    after = context.max_output_tokens - 100
    if after < MIN_OUTPUT_TOKENS:
        return None
    return _proposal(
        ticket,
        patch={
            "target": "bundle.toml",
            "section": "adapter",
            "op": "set",
            "key": "max_output_tokens",
            "value": after,
        },
        caps_check={
            "tokens_before": context.max_output_tokens,
            "tokens_after": after,
            "floor": MIN_OUTPUT_TOKENS,
        },
        expected=_expected(ticket, "dropped_by_adapter", "down"),
    )


def _op_m4(ticket: _Ticket) -> dict[str, Any] | None:
    """M-4 `threshold_shift` — `deep_urgency` 비율이 문턱을 넘으면 `deep_urgency`를 `+1`만 올린다.

    값은 상한 10·값당 세대 1회(`shifts_used`)다. 감소 분기는 없고, `min_margin_ms`는 이 연산이
    바꾸지 않는다(R-2 상한 계산에만 쓰인다) — `min_margin_ms ±100ms`는 미구현(`사용 안 함`, #25).
    """
    context = ticket.context
    escalations = [row for row in ticket.trace.routing if _str(row, "reason") == "deep_urgency"]
    if not ticket.trace.routing:
        return None
    share = _ratio_milli(len(escalations), len(ticket.trace.routing))
    if share < DEEP_URGENCY_SHARE_MILLI:
        return None
    key = "deep_urgency"
    if context.shifts_used.get(key, 0) >= 1:
        return None
    before = context.deep_urgency
    after = before + 1
    if after > 10:
        return None
    return _proposal(
        ticket,
        patch={
            "target": "bundle.toml",
            "section": "routing",
            "op": "shift",
            "key": key,
            "value": after,
        },
        caps_check={"key": key, "before": before, "after": after, "per_generation": 1},
        expected=_expected(ticket, "deep_tier_share", "down"),
    )


def _op_m5(ticket: _Ticket) -> dict[str, Any] | None:
    return _section_patch(ticket, "FIRES", SECTION_SENTENCES["FIRES"])


def _op_m6(ticket: _Ticket) -> dict[str, Any] | None:
    return _section_patch(ticket, ticket.section or "INTENT", SECTION_SENTENCES["INTENT"])


def _op_m7(ticket: _Ticket) -> dict[str, Any] | None:
    return _section_patch(ticket, "SUPPLY", SECTION_SENTENCES["SUPPLY"])


def _op_m8(ticket: _Ticket) -> dict[str, Any] | None:
    return _section_patch(ticket, "AIR", SECTION_SENTENCES["AIR"])


def _op_m9(ticket: _Ticket) -> dict[str, Any] | None:
    """M-9 `cadence_shift` — 늦은 결정의 신용이 나쁘면 cadence를 한 단계 앞당긴다."""
    context = ticket.context
    late = [_int(row, "credit_milli") for row in ticket.trace.credit if _int(row, "late") == 1]
    ontime = [_int(row, "credit_milli") for row in ticket.trace.credit if _int(row, "late") == 0]
    if len(late) < CADENCE_MIN_SAMPLES or not ontime:
        return None
    late_mean = _mean_milli(late)
    ontime_mean = _mean_milli(ontime)
    if late_mean is None or ontime_mean is None:
        return None
    if late_mean > ontime_mean - CADENCE_CREDIT_GAP_MILLI:
        return None
    presets = [value for value in CADENCE_PRESETS if value < context.cadence_ticks]
    if not presets:
        return None
    after = max(presets)
    return _proposal(
        ticket,
        patch={
            "target": "bundle.toml",
            "section": "seat",
            "op": "shift",
            "key": "cadence_ticks",
            "value": after,
        },
        caps_check={
            "cadence_before": context.cadence_ticks,
            "cadence_after": after,
            "presets": list(CADENCE_PRESETS),
        },
        expected={"credit_mean_milli": "up"},
    )


def _op_m10(ticket: _Ticket) -> dict[str, Any] | None:
    """M-10 `max_orders_tune` — 무명령·`over max_orders` 폐기가 함께 나오면 ±2(6..12)."""
    context = ticket.context
    dropped = sum(_int(row, "dropped") for row in ticket.trace.routing)
    if dropped <= 0 and (
        ticket.finding is None or ticket.finding.failure_class != "idle_no_orders"
    ):
        return None
    after = min(MAX_ORDERS_CEIL, context.max_orders + 2)
    if after == context.max_orders:
        return None
    return _proposal(
        ticket,
        patch={
            "target": "bundle.toml",
            "section": "seat",
            "op": "shift",
            "key": "max_orders",
            "value": after,
        },
        caps_check={
            "max_orders_before": context.max_orders,
            "max_orders_after": after,
            "floor": MAX_ORDERS_FLOOR,
            "ceil": MAX_ORDERS_CEIL,
        },
        expected=_expected(ticket, "idle_decision_rate", "down"),
    )


def _op_m11(ticket: _Ticket) -> dict[str, Any] | None:
    """M-11 `approval_policy_tune` — 만료가 잦으면 `A-2`→`A-1`(자동 + 사후 검토)."""
    context = ticket.context
    if context.approval_policy not in APPROVAL_POLICIES:
        return None
    if context.approval_policy == "A-1":
        return None
    after: ApprovalPolicy = "A-1" if context.approval_policy == "A-2" else "A-2"
    timeout = max(
        APPROVAL_TIMEOUT_FLOOR,
        min(APPROVAL_TIMEOUT_CEIL, context.approval_timeout_ticks - 20),
    )
    triggers = tuple(sorted(name for name in context.approval_triggers if name in TRIGGER_KINDS))
    return _proposal(
        ticket,
        patch={
            "target": "bundle.toml",
            "section": "approval",
            "op": "set",
            "key": "policy",
            "value": after,
            "timeout_ticks": timeout,
            "triggers": list(triggers),
        },
        caps_check={
            "policy_before": context.approval_policy,
            "policy_after": after,
            "timeout_ticks": timeout,
            "timeout_bounds": [APPROVAL_TIMEOUT_FLOOR, APPROVAL_TIMEOUT_CEIL],
            "triggers": list(triggers),
        },
        expected=_expected(ticket, "approval_expiry_rate", "down"),
    )


def _dominant_section(trace: SideTrace, decisions: Sequence[int]) -> str | None:
    """근거 결정들이 낸 명령의 절 다수결 — 근거가 지목하는 절(§10.3 "해당 절")."""
    if not decisions:
        return None
    by_decision = trace.rows_by_decision()
    counts: dict[str, int] = {}
    for seq in decisions:
        rows = by_decision.get(seq, ())
        if not rows:
            continue
        section = trace.section_of(seq, by_decision)
        counts[section] = counts.get(section, 0) + 1
    if not counts:
        return None
    return min(counts, key=lambda name: (-counts[name], PLAYBOOK_SECTIONS.index(name)))


def _op_r1(ticket: _Ticket) -> dict[str, Any] | None:
    """R-1 `playbook_patch` — 근거 N≥5·신용 음수일 때만 해당 절에 교정 문장 1개."""
    finding = ticket.finding
    if finding is None or not finding.learnable:
        return None
    section = (
        ticket.section
        or finding.section
        or _dominant_section(ticket.trace, finding.decisions)
        or DEFAULT_SECTION
    )
    sentence = SECTION_SENTENCES.get(section)
    if sentence is None:
        return None
    return _section_patch(ticket, section, sentence)


def _op_r2(ticket: _Ticket) -> dict[str, Any] | None:
    """R-2 `prior_recalibrate` — 실측 p95로 지연 사전 대체(세대 시작 1회, 값 1개).

    실측 p95를 그대로 쓰면 라우터가 다음 세대에서 티어를 전부 탈락시킬 수 있다 — 여유
    (`deadline_ms - prior - safety_ms`)가 `min_margin_ms`보다 작으면 `no_tier_fits`로 모델을
    한 번도 못 부른다(#20, 설계 §13.1 O-2). 그래서 **여유를 남기는 상한**으로 자른다.
    """
    context = ticket.context
    if context.prior_recalibrated:
        return None
    fast = [
        _int(row, "adapter_latency_ms")
        for row in ticket.trace.routing
        if _str(row, "chosen_tier") == "fast" and _int(row, "adapter_latency_ms") > 0
    ]
    if not fast:
        return None
    measured = percentile_int(fast, 95)
    cap = context.seat_deadline_ms - context.safety_ms - context.min_margin_ms
    after = min(measured, cap)
    before = context.prior_p95_ms.get("fast", 0)
    if after <= 0 or after == before:
        return None
    return _proposal(
        ticket,
        patch={
            "target": "bundle.toml",
            "section": "routing",
            "op": "set",
            "key": "prior_p95_ms.fast",
            "value": after,
        },
        caps_check={
            "before": before,
            "after": after,
            "measured": measured,
            "cap": cap,
            "values_changed": 1,
        },
        expected=_expected(ticket, "deadline_margin_ms", "up"),
    )


def _op_r3(ticket: _Ticket) -> dict[str, Any] | None:
    """R-3 `schema_repair` — 재시도 문구를 짧게(세대 1회)."""
    context = ticket.context
    if context.schema_retry_used:
        return None
    text = "Reply with JSON only; no prose."
    return _proposal(
        ticket,
        patch={
            "target": "prompt.toml",
            "section": "schema_retry",
            "op": "replace",
            "text": text,
        },
        caps_check={"retries_before": 0, "retries_after": 1, "per_generation": 1},
        expected=_expected(ticket, "dropped_by_adapter", "down"),
    )


def _op_r4(ticket: _Ticket) -> dict[str, Any] | None:
    """R-4 `memory_prune` — 기억이 상한을 넘으면 가장 오래된 줄을 지운다(삭제만)."""
    context = ticket.context
    measured = sum(estimate_tokens(line) for line in context.memory_lines)
    tokens = max(context.sections.get("memory", 0), measured)
    if not context.memory_lines or tokens <= MEMORY_CAP_TOKENS:
        return None
    oldest = context.memory_lines[0]
    return _proposal(
        ticket,
        patch={"target": "memory.md", "section": "MEMORY", "op": "delete", "text": oldest},
        caps_check={
            "tokens_before": tokens,
            "tokens_removed": estimate_tokens(oldest),
            "cap": MEMORY_CAP_TOKENS,
            "delete_only": True,
        },
        expected={"memory_tokens": "down"},
    )


def _op_r5(ticket: _Ticket) -> dict[str, Any] | None:
    """R-5 `prompt_section_rebalance` — 절삭이 잦으면 플레이북→기억 배분을 10% 옮긴다(총합 불변)."""
    context = ticket.context
    rows = ticket.trace.routing
    if not rows:
        return None
    trimmed = sum(1 for row in rows if _mapping(row, "prompt_budget").get("trims"))
    if _ratio_milli(trimmed, len(rows)) < TRIM_RATE_MILLI:
        return None
    playbook = context.sections.get("playbook", 0)
    moved = playbook * 10 // 100
    if moved <= 0:
        return None
    return _proposal(
        ticket,
        patch={
            "target": "bundle.toml",
            "section": "prompt",
            "op": "rebalance",
            "from": "playbook",
            "to": "memory",
            "tokens": moved,
        },
        caps_check={
            "playbook_before": playbook,
            "memory_before": context.sections.get("memory", 0),
            "tokens_moved": moved,
            "total_before": sum(context.sections.values()),
            "total_after": sum(context.sections.values()),
            "total_cap": PROMPT_CAP_TOKENS,
        },
        expected={"prompt_trim_rate": "down"},
    )


def _op_r6(ticket: _Ticket) -> dict[str, Any] | None:
    """R-6 `rationale_discipline` — SYSTEM의 근거 규칙 문장을 참조 종류가 분명한 문장으로 교체."""
    text = "Cite an existing COP or ONTOLOGY id for every claim; narrative is not evidence."
    caps = _caps_check(ticket, "system", estimate_tokens(text))
    if caps is None:
        return None
    return _proposal(
        ticket,
        patch={"target": "prompt.toml", "section": "system", "op": "replace", "text": text},
        caps_check=caps,
        expected=_expected(ticket, "rationale_dropped", "down"),
    )


#: 연산 구현 표. 상한을 넘으면 `None`이다(§10.4).
OPERATOR_IMPL: Final[Mapping[OperatorId, Callable[[_Ticket], dict[str, Any] | None]]] = (
    MappingProxyType(
        {
            "M-1": _op_m1,
            "M-2": _op_m2,
            "M-3": _op_m3,
            "M-4": _op_m4,
            "M-5": _op_m5,
            "M-6": _op_m6,
            "M-7": _op_m7,
            "M-8": _op_m8,
            "M-9": _op_m9,
            "M-10": _op_m10,
            "M-11": _op_m11,
            "R-1": _op_r1,
            "R-2": _op_r2,
            "R-3": _op_r3,
            "R-4": _op_r4,
            "R-5": _op_r5,
            "R-6": _op_r6,
        }
    )
)

#: 분류에 묶이지 않고 **상태**로 판정하는 연산(문턱을 넘을 때만 제안이 나온다).
CONTEXT_OPERATORS: Final[tuple[OperatorId, ...]] = ("M-4", "M-9", "R-4", "R-5")


def _apply(
    operator: OperatorId,
    trace: SideTrace,
    context: BundleContext,
    credit: Mapping[int, int],
    finding: Finding | None = None,
    section: str | None = None,
) -> dict[str, Any] | None:
    ticket = _Ticket(
        operator=operator,
        trace=trace,
        context=context,
        credit=credit,
        finding=finding,
        section=section,
    )
    return OPERATOR_IMPL[operator](ticket)


def _proposal_key(proposal: Mapping[str, Any]) -> tuple[str, str]:
    """중복 제안 키.

    프롬프트 문장 패치는 **(절, 문장)** 으로 접는다 — 같은 절에 같은 교정 문장을 두 번 넣는 것은
    패치 2개가 아니라 오타 1개다(§10.4 "절당 2개"를 문장 중복으로 갉아먹지 않게).
    파라미터 연산은 (연산, 절)로 접는다.
    """
    patch = proposal.get("patch")
    if isinstance(patch, dict):
        section = str(patch.get("section", ""))
        text = patch.get("text")
        if isinstance(text, str) and (section in PLAYBOOK_SECTIONS or section in SECTION_CAPS):
            return (f"text:{section}", text)
        return (str(proposal.get("operator", "")), section)
    return (str(proposal.get("operator", "")), "")


def _advance(context: BundleContext, proposal: Mapping[str, Any]) -> BundleContext:
    """프롬프트 텍스트 패치를 적용한 **가상의** 다음 상태 — 같은 반영 안의 뒤 제안이 이걸 본다."""
    patch = proposal.get("patch")
    if not isinstance(patch, dict):
        return context
    section = str(patch.get("section", ""))
    if section not in PLAYBOOK_SECTIONS and section not in SECTION_CAPS:
        return context
    applied = dict(context.patches_applied)
    applied[section] = applied.get(section, 0) + 1
    sections = dict(context.sections)
    caps = proposal.get("caps_check")
    if isinstance(caps, dict) and isinstance(caps.get("section_tokens_after"), int):
        after = int(caps["section_tokens_after"])
        bucket = "playbook" if section in PLAYBOOK_SECTIONS else section
        sections[bucket] = after
    return replace(
        context,
        patches_applied=applied,
        patches_total=context.patches_total + 1,
        sections=sections,
    )


def propose(
    trace: SideTrace, findings: Sequence[Finding], context: BundleContext
) -> tuple[dict[str, Any], ...]:
    """분류 → 제안. 같은 연산·같은 절은 한 번만, 상한 초과 연산은 **빠진다**(`None`)."""
    credit = _credit_index(trace)
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    #: 한 번의 반영 안에서도 패치 상한이 누적된다(§10.4 "세대당 3패치") — 상태를 갱신해 간다.
    working = context

    def add(operator: OperatorId, finding: Finding | None, section: str | None) -> None:
        nonlocal working
        proposal = _apply(operator, trace, working, credit, finding, section)
        if proposal is None:
            return
        key = _proposal_key(proposal)
        if key in seen:
            return
        seen.add(key)
        out.append(proposal)
        working = _advance(working, proposal)

    for finding in findings:
        for operator in TARGETING[finding.failure_class]:
            add(operator, finding, finding.section)
        if finding.failure_class == "operator_reject_repeat" and finding.section:
            mapped = SECTION_OPERATOR.get(finding.section)
            if mapped is not None:
                add(mapped, finding, finding.section)
    for operator in CONTEXT_OPERATORS:
        add(operator, None, None)
    for index, proposal in enumerate(out, start=1):
        proposal["proposal_id"] = f"p-{index:04d}"
    return tuple(out)


# ---------------------------------------------------------------------------
# 반영 — 진단 + 제안 + 다이제스트
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Reflection:
    """한 진영·한 교전의 리플렉터 산출물. 같은 입력이면 `digest`가 같다."""

    match_id: str
    side: Side
    findings: tuple[Finding, ...]
    proposals: tuple[Mapping[str, Any], ...]

    @property
    def failure_classes(self) -> tuple[FailureClass, ...]:
        return tuple(finding.failure_class for finding in self.findings)

    def cross_table(self) -> dict[str, int | None]:
        """`failure_class` → 그 분류 근거 결정의 신용 평균(§9.7 교차표). 인용은 순위로만."""
        return {finding.failure_class: finding.mean_credit_milli for finding in self.findings}

    def jsonl(self) -> str:
        """`proposals.jsonl` 본문 — 키 정렬·UTF-8. 벽시계 값은 없다."""
        lines = [
            json.dumps(dict(row), ensure_ascii=False, sort_keys=True) for row in self.proposals
        ]
        return "".join(line + "\n" for line in lines)

    def digest(self) -> str:
        """제안 파일 + 분류 목록의 sha256 — 같은 입력 두 번이 같은지 비교하는 값."""
        payload = {
            "side": self.side,
            "findings": [finding.as_dict() for finding in self.findings],
            "proposals": [dict(row) for row in self.proposals],
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def summary(self) -> dict[str, Any]:
        """`metrics`·리포트용 요약. 분류별 건수와 학습 대상만 — 점수로 접지 않는다."""
        counts: dict[str, int] = {name: 0 for name in FAILURE_CLASSES}
        for finding in self.findings:
            counts[finding.failure_class] += 1
        return {
            "schema": PROPOSAL_SCHEMA,
            "match_id": self.match_id,
            "side": self.side,
            "failure_classes": counts,
            "detected": len(self.findings),
            "learnable": [finding.failure_class for finding in self.findings if finding.learnable],
            "proposals": len(self.proposals),
            "operators": sorted({str(row.get("operator", "")) for row in self.proposals}),
            "digest": self.digest(),
        }


def reflect(trace: SideTrace, context: BundleContext | None = None) -> Reflection:
    """한 진영 트레이스 → 분류 + 제안. 순수 함수(파일을 쓰지 않는다)."""
    resolved = context or BundleContext()
    findings = diagnose(trace)
    return Reflection(
        match_id=trace.match_id,
        side=trace.side,
        findings=findings,
        proposals=propose(trace, findings, resolved),
    )


def reflect_run(root: Path | str, side: Side, context: BundleContext | None = None) -> Reflection:
    """`runs/{id}/` 디렉터리 하나 → 반영. 로더가 화이트리스트를 강제한다(I-6)."""
    source = RunTraceSource(root, side)
    trace = load_side_trace(source, side)
    return reflect(trace, context)
