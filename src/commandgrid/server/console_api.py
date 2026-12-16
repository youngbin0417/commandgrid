"""오퍼레이터 콘솔 상태 블록 — `coa`·`approval`·`moe` (설계 §4.8, SPEC §7.3, P4-9).

콘솔은 서버가 준 것만 그린다(N-18). 이 모듈은 **읽기 전용 파생**이다 — 세계·큐·장부를 바꾸지
않고, `ws.py`의 `state` 메시지에 붙일 세 블록과 ⑤ 결정 감사 추적의 행을 만든다.

**격리(I-6)** — `fog` 뷰에서 오퍼레이터는 자기 진영의 COA·승인·MOE만 본다. 상대의 COA 행,
보류 항, 승인 카운터, MOE 벡터는 **아예 만들어 넣지 않는다**(가린 값이 아니라 없는 값이다).
관전자(`spectator`) 시점에서만 양 진영이 함께 온다.

| 블록 | 재료 | 콘솔 패널 |
|---|---|---|
| `coa` | `coa.{SIDE}.jsonl` 최신 행 | ② COA |
| `approval` | `ApprovalQueue`(정책·보류 항·감사 요약) | ③ 승인 큐, ④ 지침·잠금 |
| `moe` | `evals/opeval/moe.py` 산식 + `MoeTracker` 표본 | ⑥ 작전 효과 |
| `GET .../decisions` | `routing.jsonl` + `credit.{SIDE}.jsonl` | ⑤ 결정 감사 추적 |
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.ids import Side
from ..harness.approval import APPROVAL_SCHEMA, COA_SCHEMA
from ..harness.artifacts import ArtifactStore
from ..harness.credit import RECORD_SCHEMA
from ..harness.runner import MatchRunner
from . import moe_api
from .ws import View

SIDES: tuple[Side, ...] = ("BLUE", "RED")
#: ⑤ 패널이 한 번에 받는 최대 행 수(최근 결정부터).
DECISION_LIMIT_MAX: int = 200


def _sides_for(view: View, side: Side) -> tuple[Side, ...]:
    """뷰가 보여 줄 진영. `fog`는 요청 진영 하나뿐이다."""
    return SIDES if view == "spectator" else (side,)


def coa_block(state: Mapping[str, Any], *, view: View, side: Side) -> dict[str, Any]:
    """② COA — 최신 COA 행(의도·작전 항·근거·리스크·기대 MOE·신뢰도)."""
    latest = state.get("latest")
    rows: Mapping[str, Any] = latest if isinstance(latest, Mapping) else {}
    return {
        "schema": COA_SCHEMA,
        "tick": int(state.get("tick", 0)),
        "sides": {candidate: rows.get(candidate) for candidate in _sides_for(view, side)},
    }


def approval_block(state: Mapping[str, Any], *, view: View, side: Side) -> dict[str, Any]:
    """③ 승인 큐 + ④ 지침 — 정책·트리거·제한 구역·보류 항.

    `fog`는 요청 진영의 보류 항과 **그 진영의** 감사 요약만 싣는다. 정책·시간 제한·트리거·
    제한 구역은 작전 설정(비밀 정보가 아니라 오퍼레이터의 ROE)이므로 그대로 보인다.
    """
    summary: Mapping[str, Any] = state.get("summary") or {}
    queue = [
        item
        for item in state.get("queue", [])
        if isinstance(item, Mapping) and (view == "spectator" or item.get("side") == side)
    ]
    block: dict[str, Any] = {
        "schema": APPROVAL_SCHEMA,
        "policy": state.get("policy"),
        "timeout_ticks": int(state.get("timeout_ticks", 0)),
        "enabled": bool(summary.get("enabled")),
        "on_timeout": summary.get("on_timeout"),
        "triggers": list(summary.get("triggers") or ()),
        "restricted_zones": [list(zone) for zone in summary.get("restricted_zones") or ()],
        "reserve_units": list(summary.get("reserve_units") or ()),
        "pending": len(queue),
        "queue": queue,
    }
    if view == "spectator":
        block["summary"] = dict(summary)
    else:
        block["side_summary"] = state.get("side_summary") or {}
    return block


def console_state(
    runner: MatchRunner, tracker: moe_api.MoeTracker, *, side: Side, view: View
) -> dict[str, Any]:
    """`state` 메시지에 붙는 콘솔 블록 전체(라이브 매치)."""
    state = runner.approval_state(None if view == "spectator" else side)
    sides = _sides_for(view, side)
    coa_rows = {candidate: runner.coa_rows(candidate) for candidate in SIDES}
    return {
        "coa": coa_block(state, view=view, side=side),
        "approval": approval_block(state, view=view, side=side),
        "moe": moe_api.moe_block(
            runner.world,
            tracker=tracker,
            coa_rows=coa_rows,
            routing_rows=runner.routing_rows(None if view == "spectator" else side),
            sides=sides,
        ),
    }


def decision_rows(
    runner: MatchRunner, *, side: Side | None = None, limit: int = 40
) -> dict[str, Any]:
    """⑤ 결정 감사 추적 — 라우팅 행에 신용을 조인한다.

    신용은 교전이 끝나야 확정된다(`credit.finalized`). 그 전에는 `credit_milli`가 `None`이다 —
    0으로 적으면 "신용 0"과 "아직 안 닫힌 창"이 같아진다.
    """
    bound = max(1, min(DECISION_LIMIT_MAX, limit))
    routes = runner.routing_rows(side)
    credits = {(row.side, row.decision_seq): row.credit_milli for row in runner.credit_rows(side)}
    rows = [
        {
            "tick": row.tick,
            "side": row.side,
            "decision_seq": row.decision_seq,
            "seat_id": row.seat_id,
            "tier": row.chosen_tier,
            "fallback_tier": row.fallback_tier,
            "outcome": row.outcome,
            "reason": row.reason,
            "latency_ms": row.adapter_latency_ms,
            "deadline_margin_ms": row.deadline_margin_ms,
            "orders": row.orders,
            "accepted": row.accepted,
            "dropped": row.dropped,
            "coa_id": row.coa_id,
            "approval_required": row.approval_required,
            "approval_held": row.approval_held,
            "approval_triggers": list(row.approval_triggers),
            "cost_usd_micro": row.cost_usd_micro,
            "credit_milli": credits.get((row.side, row.decision_seq)),
        }
        for row in routes[-bound:]
    ]
    return {
        "schema": "decisions-v1",
        "credit_schema": RECORD_SCHEMA,
        "match_id": runner.world.match_id,
        "tick": runner.world.tick,
        "credit_finalized": len(credits) > 0,
        "limit": bound,
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# 리플레이 — 저장된 아티팩트에서 같은 블록을 되살린다 (읽기 전용)
# ---------------------------------------------------------------------------


def _latest_coa_at(rows: Sequence[Mapping[str, Any]], tick: int) -> dict[str, Any] | None:
    """그 틱까지의 최신 COA. `verdict`는 뺀다 — 최종 판정은 아직 일어나지 않은 일이다."""
    found: dict[str, Any] | None = None
    for row in rows:
        if int(row.get("tick", 0)) <= tick:
            found = {key: value for key, value in row.items() if key != "verdict"}
        else:
            break
    return found


def _coa_rows_cached(store: ArtifactStore, side: Side) -> Sequence[Mapping[str, Any]]:
    """리플레이의 COA 행은 파일이 바뀌지 않는다 — 한 번 읽고 재사용한다."""
    path = store.path(f"coa.{side}.jsonl")
    key = (str(path), side)
    cached = _COA_CACHE.get(key)
    if cached is None:
        cached = store.read_coa(side)
        _COA_CACHE[key] = cached
    return cached


_COA_CACHE: dict[tuple[str, Side], Sequence[Mapping[str, Any]]] = {}


def replay_state(
    store: ArtifactStore,
    world: Any,
    *,
    side: Side,
    view: View,
    initial_world: Any | None = None,
) -> dict[str, Any]:
    """리플레이의 콘솔 블록 — 그 틱까지 기록된 COA와 시점 MOE.

    승인 큐는 비어 있고 `read_only=True`다(지나간 판은 승인할 수 없다). 정책·트리거는
    `metrics.json`에서, 교전 시작 편성은 `initial_world`(재생 타임라인의 첫 세계)에서 읽는다.
    """
    metrics = store.read_json("metrics.json") if store.exists("metrics.json") else {}
    approval_metrics: Mapping[str, Any] = {}
    if isinstance(metrics, Mapping) and isinstance(metrics.get("approval"), Mapping):
        approval_metrics = metrics["approval"]
    tick = int(getattr(world, "tick", 0))
    coa_sides: dict[str, Any] = {}
    for candidate in _sides_for(view, side):
        coa_sides[candidate] = _latest_coa_at(_coa_rows_cached(store, candidate), tick)
    tracker = moe_api.MoeTracker()
    tracker.prime(initial_world if initial_world is not None else world)
    return {
        "coa": {"schema": COA_SCHEMA, "tick": tick, "sides": coa_sides},
        "approval": {
            "schema": APPROVAL_SCHEMA,
            "policy": approval_metrics.get("policy"),
            "timeout_ticks": int(approval_metrics.get("timeout_ticks", 0) or 0),
            "enabled": bool(approval_metrics.get("enabled", False)),
            "on_timeout": approval_metrics.get("on_timeout"),
            "triggers": list(approval_metrics.get("triggers") or ()),
            "restricted_zones": [
                list(zone) for zone in approval_metrics.get("restricted_zones") or ()
            ],
            "reserve_units": list(approval_metrics.get("reserve_units") or ()),
            "pending": 0,
            "queue": [],
            #: 전역 요약은 관전자 시점에만 — `fog`에는 상대 진영 키·다이제스트가 실리지 않는다.
            **({"summary": dict(approval_metrics)} if view == "spectator" else {}),
            "read_only": True,
        },
        "moe": moe_api.moe_block(
            world,
            tracker=tracker,
            coa_rows={
                candidate: _coa_up_to(_coa_rows_cached(store, candidate), tick)
                for candidate in SIDES
            },
            sides=_sides_for(view, side),
        ),
    }


def _coa_up_to(rows: Sequence[Mapping[str, Any]], tick: int) -> tuple[Mapping[str, Any], ...]:
    """그 틱까지의 COA 행 — 근거 충실도가 미래의 판단을 세지 않게."""
    return tuple(row for row in rows if int(row.get("tick", 0)) <= tick)
