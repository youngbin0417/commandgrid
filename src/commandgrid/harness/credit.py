"""결정 단위 신용 — 창·중복 귀속·절단·정수 `credit_milli` (설계 §9, F-5, SD-5).

이 모듈이 지키는 것

- **결과 1비트로 접지 않는다.** 45분 교전의 결정은 진영당 약 540건인데 승패는 1비트다. 그래서
  결정 직후 창(`+150`/`+300`틱)의 국지 델타(교환·목표·보급·통신·유효 명령률)를 결정에 붙여
  신호를 수십 비트로 만든다(설계 §9.1). **가치함수가 아니다** — Σcredit ≠ 승패이고 RL 보상으로
  쓰지 않는다(§9.4). 쓰임은 순위·근거·비교다.
- **모든 값이 정수다**(N-6·§9.2). 부동소수점은 어디에도 없다. 창 나눗셈은 마지막에 한 번만
  하므로 재계산이 같은 값을 낸다.
- **아무것도 안 한 결정이 남의 성과를 받지 않는다**(§9.3). `issued=0` 결정은 교환·목표·보급·통신
  델타에서 빠지고(분할 모집단에서도 빠진다) `validity_milli`도 0이다. 남는 것은 `late` 항뿐이다.
- **겹치는 창은 균등 분할한다**(§9.3). 같은 진영에서 창이 겹치는 결정 수로 델타를 나눈다. "누가
  했는지"를 정확히 모른다는 사실을 숨기지 않고 신호를 희석한다.
- **절단은 숨기지 않는다**(§9.3). 교전 종료로 창이 잘리면 `truncated=true`로 원자료에 남기고
  집계(`mean`)에서는 뺀다. `tick < 300` 결정도 워밍업으로 집계에서 뺀다(원자료는 유지).
- **정보 격리**(§9.5). 상대 손실의 **크기**는 읽지 않는다. 확인 격추 수만 접촉 기억
  (`ContactRecord`, 관측자 진영별)에서 센다. 산출물은 진영별 파일(`credit.{SIDE}.jsonl`)뿐이다.
- **결정론**(N-9). 행은 `(side, decision_seq)` 순서로 정렬되고, 벽시계 값(호출 지연)은 행에 넣지
  않는다 — 넣으면 같은 시드 두 판의 파일이 바이트 수준에서 갈라진다. 지연은 `metrics`의 분포로만
  남기고, 행에는 판정(`status`·`late`)과 토큰·비용만 둔다.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Final, Literal

from ..core.ids import Side
from ..core.world import Objective, WorldState
from .budget import SIDES

#: 창 길이(설계 §9.3). `W_short = 150틱(3 cadence)`, `W_long = 2*W_short`.
WINDOW_SHORT_TICKS: Final[int] = 150
WINDOW_LONG_TICKS: Final[int] = 300
#: 동결된 첫 300틱은 학습 집계에서 제외한다(시드 효과 배제, §9.3). 원자료에는 남는다.
WARMUP_TICKS: Final[int] = 300
#: 신용 범위(§9.4). 0은 중립, 음수는 국지적 손해.
CREDIT_MIN: Final[int] = -1000
CREDIT_MAX: Final[int] = 1000
#: 산식 가중치(§9.4). 합 = 1,000. **동결 대상**이다(심판을 학습하지 않는다, N-23).
WEIGHT_EXCHANGE: Final[int] = 400
WEIGHT_OBJECTIVE: Final[int] = 300
WEIGHT_MSR: Final[int] = 100
WEIGHT_COMMS: Final[int] = 80
WEIGHT_VALIDITY: Final[int] = 60
WEIGHT_LATE: Final[int] = 60
#: 한 결정이 확인 격추로 받는 최대 교환 점수(§9.4 `kill_milli = min(1000, 250*kills)`).
KILL_MILLI_PER_UNIT: Final[int] = 250
#: 유효 명령률 기준선(90%) — 그 아래가 손해다(§9.4).
VALIDITY_BASELINE_PERMILLE: Final[int] = 900
#: 통신 항의 상한(유닛 수 차이, §9.4).
COMMS_CAP: Final[int] = 20
#: 행 스키마 이름. `metrics.credit.schema`에 남는다 — 도구가 어느 행 모양인지 알게.
RECORD_SCHEMA: Final[str] = "decision-trace-v2"
#: 신용 행에 들어가는 결정 상태(스케줄러 계약과 같은 철자).
DecisionStatus = Literal["OK", "TIMEOUT", "ERROR", "SKIPPED"]


def _clamp(value: int, low: int = CREDIT_MIN, high: int = CREDIT_MAX) -> int:
    return low if value < low else high if value > high else value


def percentile_int(values: Sequence[int], q: int) -> int:
    """정수 백분위(최근접 순위). 표본이 없으면 0 — 호출자가 `samples`로 빈 표본을 구분한다."""
    if not values:
        return 0
    ordered = sorted(values)
    index = (len(ordered) - 1) * max(0, min(100, q)) // 100
    return ordered[index]


@dataclass(frozen=True)
class ObjectiveView:
    """목표 하나의 점유 상태. `holder`는 **자기 진영 기준** +1/0/-1이다."""

    objective_id: str
    weight: int
    holder: int


@dataclass(frozen=True)
class SideView:
    """한 틱의 자기 진영 시야 지표(설계 §9.2). 상대 손실 **크기**는 담지 않는다(§9.5)."""

    tick: int
    own_strength: int
    msr_integrity: int
    linked_units: int
    objectives: tuple[ObjectiveView, ...]
    known_enemy: tuple[tuple[str, int], ...]
    #: 이 틱에 이 진영이 실제로 본 적 부대 수(접촉 기억). 확인 격추의 모집단이다.
    known_enemy_count: int = 0


def _holder_sign(objective: Objective, side: Side) -> int:
    if objective.holder is None:
        return 0
    return 1 if objective.holder == side else -1


def side_view(world: WorldState, side: Side) -> SideView:
    """세계 → 자기 진영 시야. 순수 함수이고 정수만 돌려준다(하네스가 소비, core는 모른다)."""
    units = world.units_of(side)
    strength = 0
    linked = 0
    for unit in units:
        strength += unit.strength
        if unit.alive and unit.comms == "LINKED":
            linked += 1
    route = world.route_of(side)
    index = world.unit_index
    known: list[tuple[str, int]] = []
    for record in world.contact_memory:
        if record.observer_side != side:
            continue
        enemy = index.get(record.enemy_unit_id)
        if enemy is None:
            continue
        known.append((record.enemy_unit_id, enemy.strength))
    known.sort(key=lambda item: item[0])
    return SideView(
        tick=world.tick,
        own_strength=strength,
        msr_integrity=0 if route is None else min(CREDIT_MAX, route.throughput),
        linked_units=linked,
        objectives=tuple(
            ObjectiveView(
                objective_id=objective.objective_id,
                weight=objective.weight,
                holder=_holder_sign(objective, side),
            )
            for objective in world.objectives
        ),
        known_enemy=tuple(known),
        known_enemy_count=len(known),
    )


@dataclass(frozen=True)
class DecisionInput:
    """하네스가 신용 장부에 넘기는 결정 1건. 수치는 전부 정수다(N-6)."""

    side: Side
    seat_id: str
    role: str
    decision_seq: int
    tick: int
    status: DecisionStatus
    issued: int
    accepted: int
    rejected_by_reason: Mapping[str, int] = field(default_factory=dict)
    order_ids: tuple[str, ...] = ()
    prompt_tokens: int = 0
    prompt_trims: tuple[str, ...] = ()
    prompt_over_cap: bool = False
    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens_in: int = 0
    cost_usd_micro: int = 0
    fallback: bool = False
    tier: str = "fixed"
    #: 라우터가 이 결정에 남긴 여유(ms, §8.2). 라우팅이 없으면 `None`이다.
    deadline_margin_ms: int | None = None
    #: 승인 게이트(설계 §9.2 오퍼레이터 열, P4-6) — 기각·만료가 노력을 갈랐는지 보는 신호다.
    approval_required: bool = False
    approval_held: int = 0


@dataclass(frozen=True)
class WindowScore:
    """한 창의 항별 점수(설계 §9.4). 값은 이미 분할이 적용된 최종 정수다."""

    exchange_milli: int
    objective_milli: int
    msr_milli: int
    comms_milli: int
    validity_milli: int
    late_milli: int
    credit_milli: int


@dataclass(frozen=True)
class DecisionRecord:
    """`credit.{SIDE}.jsonl`의 한 행 — `DecisionTrace`(설계 §9.2) + 우리 실측 필드."""

    match_id: str
    side: Side
    seat_id: str
    role: str
    decision_seq: int
    tick: int
    tier: str
    status: DecisionStatus
    issued: int
    accepted: int
    rejected_by_reason: Mapping[str, int]
    order_ids: tuple[str, ...]
    fallback: bool
    prompt_tokens: int
    prompt_trims: tuple[str, ...]
    prompt_over_cap: bool
    tokens_in: int
    tokens_out: int
    cost_usd_micro: int
    own_strength_open: int
    own_strength_lost_short: int
    own_strength_lost_long: int
    enemy_units_destroyed_short: int
    enemy_units_destroyed_long: int
    objective_holder_changes_short: int
    objective_holder_changes_long: int
    msr_integrity_open: int
    msr_integrity_close_short: int
    msr_integrity_close_long: int
    linked_units_open: int
    linked_units_close_short: int
    linked_units_close_long: int
    validity_permille: int
    deadline_margin_ms: int | None
    approval_required: bool
    approval_held: int
    late: int
    window_short: tuple[int, int]
    window_long: tuple[int, int]
    share_denominator_short: int
    share_denominator_long: int
    truncated_short: bool
    truncated_long: bool
    credit_milli_short: int
    credit_milli_long: int
    credit_milli: int

    @property
    def truncated(self) -> bool:
        return self.truncated_short or self.truncated_long

    @property
    def eval_eligible(self) -> bool:
        """집계 대상인가 — 워밍업·절단·폴백 행은 뺀다(§9.3, §4.11).

        폴백 결정은 하네스 안전망이 낸 것이지 후보의 결정이 아니다 — 모의 성공 금지.
        """
        return not self.truncated and self.tick >= WARMUP_TICKS and not self.fallback

    def as_dict(self) -> dict[str, Any]:
        """JSONL 한 줄 — 레코드 필드 전체. 키 순서는 `sort_keys`로 고정한다(결정론)."""
        return asdict(self)


def _window_delta(open_view: SideView, close_view: SideView) -> dict[str, int]:
    """창 하나의 원자료 델타. 분할은 점수 계산에서 한 번만 적용한다."""
    lost = max(0, open_view.own_strength - close_view.own_strength)
    closed = dict(close_view.known_enemy)
    kills = 0
    for unit_id, strength in open_view.known_enemy:
        if strength > 0 and unit_id in closed and closed[unit_id] == 0:
            kills += 1
    open_holders = {item.objective_id: item for item in open_view.objectives}
    changes = 0
    for item in close_view.objectives:
        before = open_holders.get(item.objective_id)
        if before is None:
            continue
        changes += item.weight * (item.holder - before.holder)
    return {
        "strength_lost": lost,
        "kills": kills,
        "objective_changes": changes,
        "msr_delta": close_view.msr_integrity - open_view.msr_integrity,
        "comms_delta": close_view.linked_units - open_view.linked_units,
    }


def score_window(
    open_view: SideView,
    close_view: SideView,
    *,
    issued: int,
    accepted: int,
    late: int,
    share: int,
) -> WindowScore:
    """창 하나 → `credit_milli`(§9.4). `share`는 겹치는 결정 수(≥1)다.

    `issued=0` 결정은 교환·목표·보급·통신 항이 0이고 `validity_milli`도 0이다 — 남의 성과를 받지
    않는다(§9.3). 분할은 가중합을 `share`로 **한 번만** 나누므로 반올림이 겹치지 않는다.
    """
    denominator = max(1, share)
    validity = 0
    if issued > 0:
        delta = _window_delta(open_view, close_view)
        own_loss = delta["strength_lost"] * 1000 // max(1, open_view.own_strength)
        kill = min(CREDIT_MAX, KILL_MILLI_PER_UNIT * delta["kills"])
        exchange = _clamp(kill - own_loss)
        objective = _clamp(delta["objective_changes"] * KILL_MILLI_PER_UNIT)
        msr = _clamp(delta["msr_delta"])
        comms = _clamp(delta["comms_delta"], -COMMS_CAP, COMMS_CAP)
    else:
        exchange = 0
        objective = 0
        msr = 0
        comms = 0
    if issued > 0:
        validity = _clamp(accepted * 1000 // issued - VALIDITY_BASELINE_PERMILLE)
    late_milli = CREDIT_MIN if late else 0
    weighted = (
        WEIGHT_EXCHANGE * exchange
        + WEIGHT_OBJECTIVE * objective
        + WEIGHT_MSR * msr
        + WEIGHT_COMMS * comms
        + denominator * (WEIGHT_VALIDITY * validity + WEIGHT_LATE * late_milli)
    )
    credit = weighted // (1000 * denominator)
    return WindowScore(
        exchange_milli=exchange,
        objective_milli=objective,
        msr_milli=msr,
        comms_milli=comms,
        validity_milli=validity,
        late_milli=late_milli,
        credit_milli=_clamp(credit),
    )


class CreditBook:
    """한 매치의 결정 장부 — 결정을 받고, 틱마다 시야를 남기고, 끝나면 창을 닫아 신용을 낸다."""

    def __init__(self, match_id: str) -> None:
        self._match_id = match_id
        self._decisions: dict[Side, list[DecisionInput]] = {side: [] for side in SIDES}
        self._views: dict[Side, dict[int, SideView]] = {side: {} for side in SIDES}
        self._records: dict[Side, tuple[DecisionRecord, ...]] = {side: () for side in SIDES}
        self._finalized = False

    @property
    def match_id(self) -> str:
        return self._match_id

    def observe(self, world: WorldState) -> None:
        """틱 하나의 시야를 남긴다. 같은 틱을 두 번 보면 첫 값이 이긴다(결정론)."""
        if self._finalized:
            return
        for side in SIDES:
            self._views[side].setdefault(world.tick, side_view(world, side))

    def record(self, decision: DecisionInput) -> None:
        """결정 하나를 장부에 넣는다. 순서는 수집 순서 = `decision_seq` 순서다."""
        if self._finalized:
            raise RuntimeError("credit book is finalized")
        self._decisions[decision.side].append(decision)

    def decision_count(self, side: Side) -> int:
        return len(self._decisions[side])

    def finalize(self) -> tuple[DecisionRecord, ...]:
        """모든 창을 닫고 신용 행을 확정한다. 여러 번 불러도 한 번만 계산한다."""
        if self._finalized:
            return self.records()
        for side in SIDES:
            self._records[side] = self._build(side)
        self._finalized = True
        return self.records()

    def records(self, side: Side | None = None) -> tuple[DecisionRecord, ...]:
        if side is not None:
            return self._records[side]
        return tuple(row for side in SIDES for row in self._records[side])

    @property
    def finalized(self) -> bool:
        return self._finalized

    def live_summary(self) -> dict[str, Any]:
        """교전 중 지표 — 창을 닫지 않고 행 수만 알린다(`GET /matches/{id}/metrics`)."""
        return {
            "schema": RECORD_SCHEMA,
            "finalized": False,
            "window_short_ticks": WINDOW_SHORT_TICKS,
            "window_long_ticks": WINDOW_LONG_TICKS,
            "warmup_ticks": WARMUP_TICKS,
            "rows": {side: len(self._decisions[side]) for side in SIDES},
        }

    def _build(self, side: Side) -> tuple[DecisionRecord, ...]:
        decisions = self._decisions[side]
        views = self._views[side]
        if not decisions:
            return ()
        ticks = sorted(views)
        last_tick = ticks[-1] if ticks else 0
        short_share = _shares([d for d in decisions], WINDOW_SHORT_TICKS)
        long_share = _shares([d for d in decisions], WINDOW_LONG_TICKS)
        rows: list[DecisionRecord] = []
        for index, decision in enumerate(decisions):
            opened = views.get(decision.tick)
            if opened is None:
                # 관측이 없는 틱의 결정(설정 오류) — 행을 버리지 않고 0으로 남긴다.
                opened = SideView(
                    tick=decision.tick,
                    own_strength=0,
                    msr_integrity=0,
                    linked_units=0,
                    objectives=(),
                    known_enemy=(),
                )
            short_close, short_truncated = _close_view(
                views, decision.tick + WINDOW_SHORT_TICKS, last_tick
            )
            long_close, long_truncated = _close_view(
                views, decision.tick + WINDOW_LONG_TICKS, last_tick
            )
            late = _late(decision.status, decision.deadline_margin_ms)
            short = score_window(
                opened,
                short_close,
                issued=decision.issued,
                accepted=decision.accepted,
                late=late,
                share=short_share[index],
            )
            long = score_window(
                opened,
                long_close,
                issued=decision.issued,
                accepted=decision.accepted,
                late=late,
                share=long_share[index],
            )
            short_delta = _window_delta(opened, short_close)
            long_delta = _window_delta(opened, long_close)
            rows.append(
                DecisionRecord(
                    match_id=self._match_id,
                    side=side,
                    seat_id=decision.seat_id,
                    role=decision.role,
                    decision_seq=decision.decision_seq,
                    tick=decision.tick,
                    tier=decision.tier,
                    status=decision.status,
                    issued=decision.issued,
                    accepted=decision.accepted,
                    rejected_by_reason=dict(sorted(decision.rejected_by_reason.items())),
                    order_ids=tuple(decision.order_ids),
                    fallback=decision.fallback,
                    prompt_tokens=decision.prompt_tokens,
                    prompt_trims=tuple(decision.prompt_trims),
                    prompt_over_cap=decision.prompt_over_cap,
                    tokens_in=decision.tokens_in,
                    tokens_out=decision.tokens_out,
                    cost_usd_micro=decision.cost_usd_micro,
                    own_strength_open=opened.own_strength,
                    own_strength_lost_short=short_delta["strength_lost"],
                    own_strength_lost_long=long_delta["strength_lost"],
                    enemy_units_destroyed_short=short_delta["kills"],
                    enemy_units_destroyed_long=long_delta["kills"],
                    objective_holder_changes_short=short_delta["objective_changes"],
                    objective_holder_changes_long=long_delta["objective_changes"],
                    msr_integrity_open=opened.msr_integrity,
                    msr_integrity_close_short=short_close.msr_integrity,
                    msr_integrity_close_long=long_close.msr_integrity,
                    linked_units_open=opened.linked_units,
                    linked_units_close_short=short_close.linked_units,
                    linked_units_close_long=long_close.linked_units,
                    validity_permille=(
                        0 if decision.issued <= 0 else decision.accepted * 1000 // decision.issued
                    ),
                    deadline_margin_ms=decision.deadline_margin_ms,
                    approval_required=decision.approval_required,
                    approval_held=decision.approval_held,
                    late=late,
                    window_short=(
                        decision.tick,
                        min(decision.tick + WINDOW_SHORT_TICKS, last_tick),
                    ),
                    window_long=(
                        decision.tick,
                        min(decision.tick + WINDOW_LONG_TICKS, last_tick),
                    ),
                    share_denominator_short=short_share[index],
                    share_denominator_long=long_share[index],
                    truncated_short=short_truncated,
                    truncated_long=long_truncated,
                    credit_milli_short=short.credit_milli,
                    credit_milli_long=long.credit_milli,
                    credit_milli=(3 * short.credit_milli + 2 * long.credit_milli) // 5,
                )
            )
        return tuple(rows)

    def jsonl(self, side: Side) -> str:
        """진영별 투영 파일 본문(§9.6). 한 줄 = 결정 1건, 키 정렬·UTF-8."""
        rows = self.records(side)
        lines = [json.dumps(row.as_dict(), ensure_ascii=False, sort_keys=True) for row in rows]
        return "".join(line + "\n" for line in lines)

    def digest(self, side: Side) -> str:
        """행 파일의 sha256 — 같은 시드 두 판이 같은지 바이트 수준에서 비교하는 값."""
        return hashlib.sha256(self.jsonl(side).encode("utf-8")).hexdigest()

    def summary(self) -> dict[str, Any]:
        """`metrics.credit` — §9.8 표를 우리가 가진 필드만큼. 빈 표본은 `samples=0`."""
        rows = self.records()
        by_side: dict[str, int | None] = {}
        for side in SIDES:
            values = [row.credit_milli for row in self.records(side) if row.eval_eligible]
            by_side[side] = sum(values) // len(values) if values else None
        eligible = [row.credit_milli for row in rows if row.eval_eligible]
        by_status: dict[str, list[int]] = {}
        by_tier: dict[str, list[int]] = {}
        excluded_warmup = 0
        excluded_truncated = 0
        for row in rows:
            value = row.credit_milli
            if row.tick >= WARMUP_TICKS:
                by_status.setdefault(row.status, []).append(value)
                by_tier.setdefault(row.tier, []).append(value)
            if row.truncated:
                excluded_truncated += 1
                continue
            if row.tick < WARMUP_TICKS:
                excluded_warmup += 1
        samples = len(eligible)
        return {
            "schema": RECORD_SCHEMA,
            "finalized": True,
            "window_short_ticks": WINDOW_SHORT_TICKS,
            "window_long_ticks": WINDOW_LONG_TICKS,
            "warmup_ticks": WARMUP_TICKS,
            "mean_milli": sum(eligible) // samples if samples else None,
            "by_side": by_side,
            "p10": percentile_int(eligible, 10) if samples else None,
            "p50": percentile_int(eligible, 50) if samples else None,
            "p90": percentile_int(eligible, 90) if samples else None,
            "by_status": {
                status: (sum(values) // len(values) if values else None)
                for status, values in sorted(by_status.items())
            },
            "by_tier": {
                tier: (sum(values) // len(values) if values else None)
                for tier, values in sorted(by_tier.items())
            },
            "samples": samples,
            "excluded_truncated": excluded_truncated,
            "excluded_warmup": excluded_warmup,
            "rows": {side: len(self.records(side)) for side in SIDES},
            "positive": sum(1 for value in eligible if value > 0),
            "negative": sum(1 for value in eligible if value < 0),
            "digest": {side: self.digest(side) for side in SIDES},
        }


def _late(status: DecisionStatus, deadline_margin_ms: int | None) -> int:
    """이 결정이 늦었는가(§9.2 `late`).

    - `TIMEOUT`은 늦은 결정이다(결과가 데드라인을 넘겼다).
    - 라우터가 남긴 여유가 **음수**면 계획 자체가 늦다는 뜻이다 — 후보가 없어 호출을 포기한
      결정(`no_tier_fits`·`budget_guard`)이 여기에 걸린다. 부르지 않은 결정도 "제때 판단하지
      못했다"는 사실은 남긴다.
    - 라우팅 이전(여유 없음)에는 타임아웃 판정만 본다(P4-5 동작 보존).
    """
    if status == "TIMEOUT":
        return 1
    return 1 if deadline_margin_ms is not None and deadline_margin_ms < 0 else 0


def _close_view(
    views: Mapping[int, SideView], close_tick: int, last_tick: int
) -> tuple[SideView, bool]:
    """창 닫는 틱의 시야. 교전이 먼저 끝났으면 마지막 시야로 **잘라서** 닫는다(§9.3)."""
    exact = views.get(close_tick)
    if exact is not None:
        return exact, False
    available = [tick for tick in views if tick <= close_tick]
    if not available:
        fallback = views[last_tick]
        return fallback, True
    return views[max(available)], True


def _shares(decisions: Sequence[DecisionInput], window: int) -> list[int]:
    """창이 겹치는 결정 수(자기 포함). `issued=0` 결정은 분할 모집단에서 빠진다(§9.3)."""
    shares: list[int] = []
    for decision in decisions:
        start = decision.tick
        end = start + window
        share = 0
        for other in decisions:
            if other.issued <= 0:
                continue
            other_start = other.tick
            other_end = other_start + window
            if other_start < end and other_end > start:
                share += 1
        shares.append(max(1, share))
    return shares
