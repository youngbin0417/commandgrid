"""Evals 지표 — 매치 하나의 지표 추출과 스위트 집계 (SPEC §8.2).

여기 있는 것은 계산이지 판정이 아니다. 매치가 남긴 `metrics.json`·`orders.jsonl`·`result.json`을
읽어 §8.2 표의 지표로 옮기고, 여러 매치를 (n, 시드 범위, 진영 스왑 여부와 함께) 묶는다.

**모의 성공 금지(AGENTS §6.3)** — 엔진이 측정하지 않는 지표는 0이 아니라 `None`(미측정)이다.
지금 그런 지표는 둘이다.

- `comms_resilience`: `COMMS_SEVERED` 이벤트에 부대 ID가 없어(이벤트 스키마는 코어 계약이다)
  두절 구간을 부대 단위로 셀 수 없다. 세는 것(`comms_severing_events`)만 보고한다.
- `friendly_fire_rate`: 엔진에 아군 오사 피해 경로가 없다. "0%"는 측정값이 아니라 모델 부재다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..core.ids import TICK_MS, Side
from ..harness.runner import percentile

#: 95% 신뢰구간.
Z_95: float = 1.96
#: 인간 개입에 대한 지원이 이만큼(틱) 안에 와야 `override_alignment`로 센다(SPEC §8.2).
SUPPORT_WINDOW_TICKS: int = 100
UNMEASURED_NOTES: tuple[str, ...] = (
    "`comms_resilience` is null (not measured): COMMS_SEVERED events carry no unit id, so a "
    "severed segment cannot be counted per unit. `comms_severing_events` is reported instead.",
    "`friendly_fire_rate` is null (not measured): the engine has no friendly-fire damage path. "
    "0% would describe the model's absence, not safety.",
)


class WilsonInterval(BaseModel):
    """비율의 Wilson 95% 구간. `n`을 함께 들고 다닌다(비율만 쓰지 않는다, AGENTS §6.1)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    low: float
    high: float
    n: int
    z: float = Z_95
    method: str = "wilson"


def wilson_interval(successes: float, n: int, *, z: float = Z_95) -> WilsonInterval:
    """`wins + 0.5·draws` 같은 소수 성공 수를 받는 Wilson 구간. `n = 0`이면 0~1을 돌려준다."""
    if n <= 0:
        return WilsonInterval(low=0.0, high=1.0, n=0, z=z)
    p = min(1.0, max(0.0, successes / n))
    denominator = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / denominator
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return WilsonInterval(
        low=round(max(0.0, center - spread), 4), high=round(min(1.0, center + spread), 4), n=n, z=z
    )


class SideUsage(BaseModel):
    """진영 하나의 모델 소비 (`metrics.json`의 `llm.<SIDE>`). 룰봇은 전부 0이다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens_in: int = 0
    cache_hit_ratio: float = 0.0
    model_latency_ms_avg: float = 0.0
    cost_usd_micro: int = 0
    cost_usd_milli: int = 0
    orders_dropped: int = 0
    retries: int = 0
    decision_latency_ms_p50: float | None = None
    decision_latency_ms_p95: float | None = None
    decision_samples: int = 0

    @property
    def cost_usd(self) -> float:
        return round(self.cost_usd_micro / 1_000_000, 6)


class OverrideMetrics(BaseModel):
    """인간 개입 트랙(SPEC §8.2 `override_alignment`·`override_support_latency`).

    인간 명령에 대한 **지원**은 같은 진영·같은 제대(`formation_id`)의 AI 수락 명령이
    `SUPPORT_WINDOW_TICKS` 안에 온 것으로 센다. 사람이 없던 매치는 `orders = 0`,
    `override_alignment = None`(측정 대상 없음)이다.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    orders: int = 0
    accepted: int = 0
    rejected: int = 0
    aligned: int = 0
    override_alignment: float | None = None
    support_latency_ticks_p50: float | None = None
    support_latency_ticks_p95: float | None = None
    support_latency_ms_p50: float | None = None
    support_latency_ms_p95: float | None = None


class MatchRow(BaseModel):
    """매치 한 판의 §8.2 지표. 스위트 리포트의 원자료다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    match_id: str
    matchup: str
    seed: int
    a_agent: str
    b_agent: str
    a_side: Side
    winner_side: Side | None
    winner_agent: str | None
    ticks: int
    end_reason: str
    stopped: bool
    score: dict[str, int] = Field(default_factory=dict)
    #: 발행된 명령이 하나도 없으면 `None`(미측정)이다 — 1.0으로 두면 "완벽"으로 읽힌다.
    order_validity: float | None = None
    orders_accepted: int = 0
    orders_rejected: int = 0
    orders_dropped: int = 0
    by_reason: dict[str, int] = Field(default_factory=dict)
    decision_timeouts: int = 0
    msr_uptime: dict[str, float] = Field(default_factory=dict)
    comms_severing_events: int = 0
    comms_resilience: float | None = None
    #: 결정 단위 신용 평균(§9.4) — 진영별. 순위·근거용이고 승패의 대체가 아니다.
    credit_mean_milli: dict[str, int] = Field(default_factory=dict)
    friendly_fire_rate: float | None = None
    human: OverrideMetrics = Field(default_factory=OverrideMetrics)
    llm: dict[str, SideUsage] = Field(default_factory=dict)
    tactical_efficiency: dict[str, dict[str, float | None]] = Field(default_factory=dict)
    cost_usd_micro: int = 0
    cost_usd_milli: int = 0
    duration_wall_seconds: float = 0.0
    artifacts: str | None = None
    #: 인간 트랙이 낸 개입 시도(스크립트 파일럿). 대역이라는 사실을 지우지 않는다.
    human_script: list[dict[str, Any]] = Field(default_factory=list)
    #: 결정적 장면 3개(틱·이벤트) — §8.4 3절.
    scenes: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def cost_usd(self) -> float:
        return round(self.cost_usd_micro / 1_000_000, 6)

    def agent_on(self, side: Side) -> str:
        return self.a_agent if side == self.a_side else self.b_agent

    @property
    def winner_is_a(self) -> bool | None:
        if self.winner_side is None:
            return None
        return self.winner_side == self.a_side


class Stat(BaseModel):
    """값 하나의 요약. `n`이 0이면 전부 None이다(빈 평균을 0으로 쓰지 않는다)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    n: int
    mean: float | None = None
    min: float | None = None
    max: float | None = None
    p50: float | None = None
    p95: float | None = None
    total: float | None = None


def summarize(values: Sequence[float], *, ndigits: int = 4) -> Stat:
    """정렬·백분위·합계를 한 번에. 빈 입력은 `n = 0`짜리 `Stat`이다."""
    if not values:
        return Stat(n=0)
    ordered = sorted(float(value) for value in values)
    return Stat(
        n=len(ordered),
        mean=round(sum(ordered) / len(ordered), ndigits),
        min=round(ordered[0], ndigits),
        max=round(ordered[-1], ndigits),
        p50=round(percentile(ordered, 50), ndigits),
        p95=round(percentile(ordered, 95), ndigits),
        total=round(sum(ordered), ndigits),
    )


def _get(mapping: Mapping[str, Any], *keys: str) -> Any:
    current: Any = mapping
    for key in keys:
        if not isinstance(current, Mapping):
            return None
        current = current.get(key)
    return current


def _int(value: Any, default: int = 0) -> int:
    return int(value) if isinstance(value, int | float) else default


def _float(value: Any, default: float = 0.0) -> float:
    return float(value) if isinstance(value, int | float) else default


def _optional_float(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def _micro(payload: Mapping[str, Any]) -> int:
    """비용(µUSD). `cost_usd_micro`가 없으면 밀리 값을 환산한다(구 아티팩트 호환)."""
    micro = payload.get("cost_usd_micro")
    if isinstance(micro, int | float):
        return int(micro)
    return _int(payload.get("cost_usd_milli")) * 1000


def _side_usage(payload: Mapping[str, Any]) -> SideUsage:
    return SideUsage(
        calls=_int(payload.get("calls")),
        tokens_in=_int(payload.get("tokens_in")),
        tokens_out=_int(payload.get("tokens_out")),
        cached_tokens_in=_int(payload.get("cached_tokens_in")),
        cache_hit_ratio=_float(payload.get("cache_hit_ratio")),
        model_latency_ms_avg=_float(payload.get("latency_ms_avg")),
        cost_usd_micro=_micro(payload),
        cost_usd_milli=_int(payload.get("cost_usd_milli")),
        orders_dropped=_int(payload.get("orders_dropped")),
        retries=_int(payload.get("retries")),
        decision_latency_ms_p50=_optional_float(_get(payload, "decision_latency_ms", "p50")),
        decision_latency_ms_p95=_optional_float(_get(payload, "decision_latency_ms", "p95")),
        decision_samples=_int(_get(payload, "decision_latency_ms", "samples")),
    )


#: 명령이 지시하는 부대 필드(우선순위). `target_unit_id`와 같은 순서를 따른다.
TARGET_UNIT_FIELDS: tuple[str, ...] = (
    "unit_id",
    "battery_id",
    "supplier_id",
    "receiver_id",
    "spotter_id",
    "target_unit_id",
)


def _target_unit(order: Mapping[str, Any]) -> str | None:
    for name in TARGET_UNIT_FIELDS:
        value = order.get(name)
        if isinstance(value, str):
            return value
    return None


def _formation_of(order: Mapping[str, Any], formations: Mapping[str, str]) -> str | None:
    """명령이 향한 제대. 봉투에 있으면 그것, 없으면 부대→제대 표에서 찾는다.

    룰봇은 `issuer = BOT`으로 제대를 봉투에 넣지 않는다. 그래서 부대 ID로 되짚을 수 있어야
    `override_alignment`가 0으로 무너지지 않는다.
    """
    declared = order.get("formation_id")
    if isinstance(declared, str):
        return declared
    unit = _target_unit(order)
    return None if unit is None else formations.get(unit)


def _override_metrics(
    orders: Sequence[Mapping[str, Any]], formations: Mapping[str, str]
) -> OverrideMetrics:
    """인간 명령·지원 명령을 `orders.jsonl` 행에서 센다(수락된 것만 지원으로 인정한다).

    지원은 같은 진영·같은 **제대**의 AI 수락 명령이 개입 뒤 `SUPPORT_WINDOW_TICKS` 안에 온 것으로
    센다. 제대를 알 수 없는 개입은 비율에서 뺀다(0으로 깎지 않는다).
    """
    human_rows: list[Mapping[str, Any]] = []
    agent_support: dict[tuple[str, str], list[int]] = {}
    for row in orders:
        order = row.get("order")
        if not isinstance(order, Mapping):
            continue
        status = row.get("status")
        source = row.get("source")
        side = str(order.get("side", ""))
        formation = _formation_of(order, formations)
        tick = _int(order.get("issued_at_tick"))
        if source == "human":
            if status == "ACCEPT":
                human_rows.append(row)
            continue
        if status == "ACCEPT" and formation is not None:
            agent_support.setdefault((side, formation), []).append(tick)
    accepted = len(human_rows)
    support_ticks: list[int] = []
    judged = 0
    for row in human_rows:
        order = row.get("order")
        assert isinstance(order, Mapping)  # 위에서 걸렀다
        formation = _formation_of(order, formations)
        if formation is None:
            continue  # 제대를 모르면 "지원"을 셀 수 없다 → 비율에서 제외
        judged += 1
        tick = _int(order.get("issued_at_tick"))
        side = str(order.get("side", ""))
        later = [
            candidate
            for candidate in agent_support.get((side, formation), [])
            if tick < candidate <= tick + SUPPORT_WINDOW_TICKS
        ]
        if later:
            support_ticks.append(min(later) - tick)
    submitted = sum(1 for row in orders if row.get("source") == "human")
    rejected = submitted - accepted
    alignment = round(len(support_ticks) / judged, 4) if judged else None
    return OverrideMetrics(
        orders=submitted,
        accepted=accepted,
        rejected=rejected,
        aligned=len(support_ticks),
        override_alignment=alignment,
        support_latency_ticks_p50=(
            round(percentile(support_ticks, 50), 2) if support_ticks else None
        ),
        support_latency_ticks_p95=(
            round(percentile(support_ticks, 95), 2) if support_ticks else None
        ),
        support_latency_ms_p50=(
            round(percentile(support_ticks, 50) * TICK_MS, 1) if support_ticks else None
        ),
        support_latency_ms_p95=(
            round(percentile(support_ticks, 95) * TICK_MS, 1) if support_ticks else None
        ),
    )


def match_row(
    *,
    match_id: str,
    matchup: str,
    seed: int,
    a_agent: str,
    b_agent: str,
    a_side: Side,
    result: Mapping[str, Any],
    metrics: Mapping[str, Any],
    orders: Sequence[Mapping[str, Any]] = (),
    artifacts: str | None = None,
    human_script: Sequence[Mapping[str, Any]] = (),
    scenes: Sequence[Mapping[str, Any]] = (),
    llm_sides: frozenset[str] = frozenset({"BLUE", "RED"}),
    formations: Mapping[str, str] | None = None,
) -> MatchRow:
    """매치 결과·지표·명령 로그 → `MatchRow` (SPEC §8.2).

    `llm_sides`는 이 매치에서 LLM을 쓴 진영이다. 룰봇 진영의 `llm.<SIDE>` 계상은 모델 호출이
    아니라 관측 횟수라서 0으로 둔다 — 룰봇의 호출 수를 모델 호출로 읽으면 안 된다.
    `formations`는 부대 → 제대 표다(인간 개입의 지원을 같은 제대로 세는 데 쓴다).
    """
    winner_side = result.get("winner")
    winner = winner_side if winner_side in ("BLUE", "RED") else None
    llm: dict[str, SideUsage] = {}
    for side in ("BLUE", "RED"):
        payload = _get(metrics, "llm", side)
        if side not in llm_sides or not isinstance(payload, Mapping):
            continue
        # `decision_latency_ms`는 `llm` 밖(진영별)에 있다 — 한 곳으로 모아 읽는다.
        latency = _get(metrics, "decision_latency_ms", side)
        merged = dict(payload)
        if isinstance(latency, Mapping):
            merged["decision_latency_ms"] = latency
        llm[side] = _side_usage(merged)
    score = {side: _int(_get(result, "score", side)) for side in ("BLUE", "RED")}
    msr = {
        side: _float(_get(metrics, "msr_uptime", side))
        for side in ("BLUE", "RED")
        if _get(metrics, "msr_uptime", side) is not None
    }
    efficiency: dict[str, dict[str, float | None]] = {}
    for side in ("BLUE", "RED"):
        usage = llm.get(side)
        side_tokens = 0 if usage is None else usage.tokens_in
        model_ms = 0.0 if usage is None else usage.model_latency_ms_avg * usage.calls
        efficiency[side] = {
            "score_per_1k_tokens": (
                round(score[side] / (side_tokens / 1000), 4) if side_tokens else None
            ),
            "score_per_model_second": (
                round(score[side] / (model_ms / 1000), 4) if model_ms else None
            ),
        }
    return MatchRow(
        match_id=match_id,
        matchup=matchup,
        seed=seed,
        a_agent=a_agent,
        b_agent=b_agent,
        a_side=a_side,
        winner_side=winner,
        winner_agent=(a_agent if winner == a_side else b_agent) if winner else None,
        ticks=_int(_get(metrics, "ticks")),
        end_reason=str(result.get("end_reason", "?")),
        stopped=bool(result.get("stopped", False)),
        score=score,
        order_validity=(
            _float(_get(metrics, "order_validity"), 1.0)
            if _int(_get(metrics, "orders", "accepted"))
            + _int(_get(metrics, "orders", "rejected"))
            + _int(_get(metrics, "orders", "dropped_by_adapter"))
            > 0
            else None
        ),
        orders_accepted=_int(_get(metrics, "orders", "accepted")),
        orders_rejected=_int(_get(metrics, "orders", "rejected")),
        orders_dropped=_int(_get(metrics, "orders", "dropped_by_adapter")),
        by_reason={
            str(reason): _int(count)
            for reason, count in (_get(metrics, "orders", "by_reason") or {}).items()
        },
        decision_timeouts=_int(_get(metrics, "decisions", "TIMEOUT")),
        msr_uptime=msr,
        comms_severing_events=_int(_get(metrics, "comms_severing_events")),
        credit_mean_milli={
            str(side): int(value)
            for side, value in (_get(metrics, "credit", "by_side") or {}).items()
            if isinstance(value, int | float)
        },
        human=_override_metrics(orders, formations or {}),
        llm=llm,
        tactical_efficiency=efficiency,
        cost_usd_micro=sum(usage.cost_usd_micro for usage in llm.values()),
        cost_usd_milli=sum(usage.cost_usd_milli for usage in llm.values()),
        duration_wall_seconds=_float(_get(metrics, "duration_wall_seconds")),
        artifacts=artifacts,
        human_script=[dict(item) for item in human_script],
        scenes=[dict(item) for item in scenes],
    )


class MatchupSummary(BaseModel):
    """같은 매치업(같은 두 에이전트)의 여러 시드·좌석을 묶은 표 한 줄 (SPEC §8.2·§8.4)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    a_agent: str
    b_agent: str
    human: str = "none"
    swap: bool = True
    n: int = 0
    seeds: list[int] = Field(default_factory=list)
    stopped_by_budget: bool = False
    #: A와 B가 같은 에이전트인가(자기 대전). 비교가 아니라 좌석 편향 기준선이다.
    self_play: bool = False
    a_wins: int = 0
    b_wins: int = 0
    wins: dict[str, int] = Field(default_factory=dict)
    draws: int = 0
    seat_wins: dict[str, int] = Field(default_factory=dict)
    a_win_rate: float = 0.0
    a_win_rate_ci: WilsonInterval = Field(default_factory=lambda: wilson_interval(0.0, 0))
    blue_seat_win_rate: float = 0.0
    ticks: Stat = Field(default_factory=lambda: Stat(n=0))
    order_validity: Stat = Field(default_factory=lambda: Stat(n=0))
    msr_uptime: dict[str, Stat] = Field(default_factory=dict)
    #: 진영별 `credit.mean_milli` 분포(설계 §9.8). 표에는 참고로 병기하고 단독 인용은 금지다.
    credit_mean_milli: dict[str, Stat] = Field(default_factory=dict)
    comms_severing_events: Stat = Field(default_factory=lambda: Stat(n=0))
    human_orders: int = 0
    override_alignment: Stat = Field(default_factory=lambda: Stat(n=0))
    override_support_latency_ms: Stat = Field(default_factory=lambda: Stat(n=0))
    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens_in: int = 0
    cache_hit_ratio: float = 0.0
    calls: int = 0
    model_latency_ms_avg: float = 0.0
    decision_latency_ms_p95: float = 0.0
    cost_usd_micro: int = 0
    cost_usd_milli: int = 0
    orders_dropped: int = 0
    retries: int = 0
    decision_timeouts: int = 0
    matches: list[MatchRow] = Field(default_factory=list)

    @property
    def cost_usd(self) -> float:
        return round(self.cost_usd_micro / 1_000_000, 6)


def summarize_matchup(
    *,
    name: str,
    rows: Sequence[MatchRow],
    a_agent: str,
    b_agent: str,
    human: str = "none",
    swap: bool = True,
    stopped_by_budget: bool = False,
) -> MatchupSummary:
    """매치 행들을 §8.2 표로 접는다. `n`은 **실제로 돈 매치 수**다(성공한 것만 세지 않는다)."""
    n = len(rows)
    draws = 0
    a_wins = 0
    b_wins = 0
    seat_wins = {"BLUE": 0, "RED": 0}
    for row in rows:
        if row.winner_side is None:
            draws += 1
            continue
        seat_wins[row.winner_side] = seat_wins.get(row.winner_side, 0) + 1
        if row.winner_is_a:
            a_wins += 1
        else:
            b_wins += 1
    wins: dict[str, int] = {}
    for row in rows:
        if row.winner_side is None:
            continue
        agent = row.agent_on(row.winner_side)
        wins[agent] = wins.get(agent, 0) + 1
    a_successes = a_wins + 0.5 * draws
    tokens_in = sum(usage.tokens_in for row in rows for usage in row.llm.values())
    cached = sum(usage.cached_tokens_in for row in rows for usage in row.llm.values())
    calls = sum(usage.calls for row in rows for usage in row.llm.values())
    latency_weighted = sum(
        usage.model_latency_ms_avg * usage.calls for row in rows for usage in row.llm.values()
    )
    decision_p95 = [
        usage.decision_latency_ms_p95
        for row in rows
        for usage in row.llm.values()
        if usage.decision_latency_ms_p95 is not None
    ]
    return MatchupSummary(
        name=name,
        a_agent=a_agent,
        b_agent=b_agent,
        human=human,
        swap=swap,
        n=n,
        seeds=sorted({row.seed for row in rows}),
        stopped_by_budget=stopped_by_budget,
        self_play=a_agent == b_agent,
        a_wins=a_wins,
        b_wins=b_wins,
        wins=wins,
        draws=draws,
        seat_wins=seat_wins,
        a_win_rate=round(a_successes / n, 4) if n else 0.0,
        a_win_rate_ci=wilson_interval(a_successes, n),
        blue_seat_win_rate=round((seat_wins["BLUE"] + 0.5 * draws) / n, 4) if n else 0.0,
        ticks=summarize([float(row.ticks) for row in rows], ndigits=1),
        order_validity=summarize(
            [row.order_validity for row in rows if row.order_validity is not None]
        ),
        msr_uptime={
            side: summarize([row.msr_uptime[side] for row in rows if side in row.msr_uptime])
            for side in ("BLUE", "RED")
        },
        comms_severing_events=summarize([float(row.comms_severing_events) for row in rows]),
        credit_mean_milli={
            side: summarize([float(row.credit_mean_milli[side]) for row in rows])
            if any(side in row.credit_mean_milli for row in rows)
            else Stat(n=0)
            for side in ("BLUE", "RED")
        },
        human_orders=sum(row.human.orders for row in rows),
        override_alignment=summarize(
            [
                row.human.override_alignment
                for row in rows
                if row.human.override_alignment is not None
            ]
        ),
        override_support_latency_ms=summarize(
            [
                row.human.support_latency_ms_p50
                for row in rows
                if row.human.support_latency_ms_p50 is not None
            ],
            ndigits=1,
        ),
        tokens_in=tokens_in,
        tokens_out=sum(usage.tokens_out for row in rows for usage in row.llm.values()),
        cached_tokens_in=cached,
        cache_hit_ratio=round(cached / tokens_in, 4) if tokens_in else 0.0,
        calls=calls,
        model_latency_ms_avg=round(latency_weighted / calls, 1) if calls else 0.0,
        decision_latency_ms_p95=round(max(decision_p95), 1) if decision_p95 else 0.0,
        cost_usd_micro=sum(row.cost_usd_micro for row in rows),
        cost_usd_milli=sum(row.cost_usd_milli for row in rows),
        orders_dropped=sum(row.orders_dropped for row in rows),
        retries=sum(usage.retries for row in rows for usage in row.llm.values()),
        decision_timeouts=sum(row.decision_timeouts for row in rows),
        matches=list(rows),
    )
