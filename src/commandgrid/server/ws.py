"""WebSocket 스트림 메시지 — 전체 상태 1 Hz, 델타 10 Hz, 이벤트 (SPEC §7.3).

관전자는 서버 상태를 **읽기만** 한다. 클라이언트가 규칙을 계산하지 않으므로 서버와 화면이
어긋날 수 없다(N-18). 메시지는 틱 번호로만 진행하므로 8배속·가속 모드에서도 같은 순서다.

`view`는 화면이 무엇을 볼 수 있는지를 정한다.

- `spectator` — 양 진영 전체(관전자 시점). 기본값.
- `fog` — 요청한 `side`가 실제로 아는 것만. 아군 부대·접촉 기억·자기 보급로·자기 소티.

지형·목표·기동 한계 같은 정적 정보는 `GET /matches/{id}/map`이, 접촉 범위 계산은 서버가
한다(`threat_rings`). 클라이언트는 받은 값만 그린다.

**콘솔 블록**(P4-9, 설계 §4.8): `state`에는 `coa`·`approval`·`moe`가 **추가**된다(additive).
블록의 내용·격리는 `console_api`가 만든다 — 여기서는 붙이기만 한다. `fog` 뷰에서 격리는
`console_api`가 이미 적용했으므로 `state`는 요청 진영의 것만 담는다(I-6).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Literal

from ..core.comms import Jammer
from ..core.ids import Side
from ..core.snapshot import Contact, build_snapshot
from ..core.supply import SupplyRoute
from ..core.units import Unit
from ..core.world import Objective, WorldState

#: 전체 상태 주기(틱). 1틱 = 100 ms이므로 100틱 = 1초다.
STATE_EVERY_TICKS: int = 100
#: 델타 주기(틱). 1틱 = 10 Hz.
DELTA_EVERY_TICKS: int = 1
#: 화면 시점. `fog`는 관측 진영이 아는 것만 보낸다.
View = Literal["spectator", "fog"]


def sector_row(sector: Any) -> list[int]:
    return [sector.x, sector.y]


def _visible(unit: Unit, *, side: Side, view: View) -> bool:
    return view == "spectator" or unit.side == side


def unit_row(unit: Unit) -> dict[str, Any]:
    return {
        "unit_id": unit.unit_id,
        "name": unit.name,
        "side": unit.side,
        "kind": unit.kind,
        "formation_id": unit.formation_id,
        "sector": sector_row(unit.sector),
        "waypoint": None if unit.waypoint is None else sector_row(unit.waypoint),
        "strength": unit.strength,
        "morale": unit.morale,
        "ammo": unit.ammo,
        "fuel": unit.fuel,
        "suppression": unit.suppression,
        "comms": unit.comms,
        "task": unit.task,
        "posture": unit.posture,
        "control": unit.control,
        "rounds_fired": unit.rounds_fired,
    }


def unit_rows(
    world: WorldState, *, side: Side = "BLUE", view: View = "spectator"
) -> list[dict[str, Any]]:
    return [
        unit_row(unit)
        for unit in sorted(world.units, key=lambda u: u.unit_id)
        if _visible(unit, side=side, view=view)
    ]


def contact_rows(contacts: tuple[Contact, ...], *, side: Side) -> list[dict[str, Any]]:
    return [
        {
            "owner": side,
            "track_id": contact.track_id,
            "kind_guess": contact.kind_guess,
            "sector": sector_row(contact.sector_estimate),
            "uncertainty": contact.uncertainty,
            "confidence": contact.confidence,
            "age_ticks": contact.age_ticks,
        }
        for contact in contacts
    ]


def objective_rows(world: WorldState) -> list[dict[str, Any]]:
    """목표 점유 상태. 라벨(A/B/C…)은 정렬된 목표 ID 순서로 붙인다(화면 표기용)."""
    rows: list[dict[str, Any]] = []
    for index, objective in enumerate(sorted(world.objectives, key=lambda o: o.objective_id)):
        rows.append(objective_row(objective, label=_label(index)))
    return rows


def _label(index: int) -> str:
    return chr(ord("A") + index) if index < 26 else str(index + 1)


def objective_row(objective: Objective, *, label: str = "") -> dict[str, Any]:
    return {
        "objective_id": objective.objective_id,
        "label": label,
        "name": objective.name,
        "sector": sector_row(objective.sector),
        "weight": objective.weight,
        "holder": objective.holder,
        "held_ticks": objective.held_ticks,
        "required_hold_ticks": objective.required_hold_ticks,
        "hold_victory": objective.hold_victory,
        "ever_contested": objective.ever_contested,
    }


def supply_row(route: SupplyRoute) -> dict[str, Any]:
    return {
        "side": route.side,
        "route_id": route.route_id,
        "mode": route.mode,
        "status": route.status,
        "throughput": route.throughput,
        "uptime_ratio_milli": 0,
        "origin": sector_row(route.origin),
        "destination": sector_row(route.destination),
        "severed_since": route.severed_since,
        "segments": [
            {
                "segment_id": segment.segment_id,
                "a": sector_row(segment.a),
                "b": sector_row(segment.b),
                "capacity": segment.capacity,
                "interdiction": segment.interdiction,
                "throughput": segment.throughput,
            }
            for segment in route.segments
        ],
    }


def supply_rows(
    world: WorldState, *, side: Side = "BLUE", view: View = "spectator"
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for route in sorted(world.supply, key=lambda r: r.side):
        if view == "fog" and route.side != side:
            continue
        row = supply_row(route)
        row["uptime_ratio_milli"] = min(1000, route.uptime_ticks * 1000 // max(1, world.tick))
        rows.append(row)
    return rows


def sortie_rows(
    world: WorldState, *, side: Side = "BLUE", view: View = "spectator"
) -> list[dict[str, Any]]:
    return [
        {
            "sortie_id": sortie.sortie_id,
            "side": sortie.side,
            "role": sortie.role,
            "sector": sector_row(sortie.sector),
            "state": sortie.state,
            "fuel": sortie.fuel,
            "station_ticks": sortie.station_ticks,
            "kills": sortie.kills,
            "mission": sortie.mission,
        }
        for sortie in sorted(world.sorties, key=lambda s: s.sortie_id)
        if view == "spectator" or sortie.side == side
    ]


def jammer_rows(
    world: WorldState, *, side: Side = "BLUE", view: View = "spectator"
) -> list[dict[str, Any]]:
    """재머의 영향권. 관측 시점에서는 아군 재머만 보낸다(적 재머 위치는 정찰의 몫)."""

    def visible(jammer: Jammer) -> bool:
        return view == "spectator" or jammer.side == side

    return [
        {
            "side": jammer.side,
            "sector": sector_row(jammer.sector),
            "radius": jammer.radius,
            "strength": jammer.strength,
        }
        for jammer in sorted(world.jammers, key=lambda j: (j.side, j.jammer_id))
        if visible(jammer)
    ]


def lock_rows(
    world: WorldState, *, side: Side = "BLUE", view: View = "spectator"
) -> list[dict[str, Any]]:
    return [
        {
            "unit_id": lock.unit_id,
            "side": lock.side,
            "since_tick": lock.since_tick,
            "until_tick": lock.until_tick,
        }
        for lock in sorted(world.human_locks, key=lambda row: (row.unit_id, row.side))
        if view == "spectator" or lock.side == side
    ]


def threat_rings(
    world: WorldState, *, side: Side = "BLUE", view: View = "spectator"
) -> list[dict[str, Any]]:
    """방공 위협권(SAM 관측 반경). 화면이 반경을 계산하지 않도록 서버가 값을 준다."""
    radius = world.baked.sensor_of("SAM")
    rings: list[dict[str, Any]] = [
        {
            "side": unit.side,
            "sector": sector_row(unit.sector),
            "radius": radius,
            "source": "unit",
        }
        for unit in sorted(world.units, key=lambda u: u.unit_id)
        if unit.kind == "SAM" and unit.alive and _visible(unit, side=side, view=view)
    ]
    if view == "fog":
        for contact in build_snapshot(world, side, "COMMANDER").contacts:
            if contact.kind_guess == "SAM":
                rings.append(
                    {
                        "side": side,
                        "sector": sector_row(contact.sector_estimate),
                        "radius": radius,
                        "source": "contact",
                    }
                )
    return rings


def state_message(
    world: WorldState,
    *,
    side: Side = "BLUE",
    view: View = "spectator",
    console: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """전체 상태. 접촉은 요청한 진영이 실제로 아는 것만 담는다(정보 비대칭 유지).

    `console`은 콘솔 블록(`coa`·`approval`·`moe`)이다. 주지 않으면 붙지 않는다 — 리플레이·
    단위 테스트처럼 큐가 없는 경로도 같은 함수를 쓴다.
    """
    contacts = build_snapshot(world, side, "COMMANDER").contacts
    message: dict[str, Any] = {
        "type": "state",
        "match_id": world.match_id,
        "tick": world.tick,
        "phase": world.phase,
        "winner": world.winner,
        "score": {"BLUE": world.score("BLUE"), "RED": world.score("RED")},
        "time_limit_ticks": world.time_limit_ticks,
        "beachhead_ticks": world.beachhead_ticks,
        "view": view,
        "side": side,
        "units": unit_rows(world, side=side, view=view),
        "contacts": contact_rows(contacts, side=side),
        "objectives": objective_rows(world),
        "supply": supply_rows(world, side=side, view=view),
        "sorties": sortie_rows(world, side=side, view=view),
        "jammers": jammer_rows(world, side=side, view=view),
        "threat_rings": threat_rings(world, side=side, view=view),
        "human_controlled": sorted(
            lock.unit_id for lock in world.human_locks if view == "spectator" or lock.side == side
        ),
        "human_locks": lock_rows(world, side=side, view=view),
    }
    if console is not None:
        message.update(console)
    return message


def event_message(event: Any) -> dict[str, Any]:
    return {
        "type": "event",
        "tick": event.tick,
        "event_id": event.event_id,
        "kind": event.kind,
        "side": event.side,
        "sector": None if event.sector is None else sector_row(event.sector),
        "summary": event.summary,
        "magnitude": event.magnitude,
    }


def _event_visible(event: Any, *, side: Side, view: View) -> bool:
    """`fog`는 자기 진영 이벤트와 공개(중립) 이벤트만 — 상대 이벤트는 위치·요약을 숨긴다(I-6)."""
    if view == "spectator":
        return True
    return event.side is None or event.side == side


class StreamSession:
    """연결 하나의 진행 상태. 같은 틱을 두 번 보내지 않고, 바뀐 부대만 델타로 보낸다."""

    def __init__(
        self,
        *,
        side: Side = "BLUE",
        view: View = "spectator",
        console: Callable[[WorldState], Mapping[str, Any]] | None = None,
    ) -> None:
        self._side = side
        self._view = view
        #: 콘솔 블록 공급자 — 전체 상태를 보낼 때마다 그 세계로 한 번 부른다(격리는 공급자가).
        self._console = console
        self._units: dict[str, dict[str, Any]] = {}
        self._last_state_tick = -1
        self._last_event_tick = -1
        self._sent_tick = -1

    def _state(self, world: WorldState) -> dict[str, Any]:
        return state_message(
            world,
            side=self._side,
            view=self._view,
            console=None if self._console is None else self._console(world),
        )

    def pull(self, world: WorldState) -> list[dict[str, Any]]:
        """이번 폴링에서 보낼 메시지들. 틱이 그대로면 빈 목록."""
        if world.tick == self._sent_tick:
            return []
        self._sent_tick = world.tick
        messages: list[dict[str, Any]] = []
        current = {
            row["unit_id"]: row for row in unit_rows(world, side=self._side, view=self._view)
        }
        full = self._last_state_tick < 0 or world.tick - self._last_state_tick >= STATE_EVERY_TICKS
        if full:
            messages.append(self._state(world))
            self._last_state_tick = world.tick
        else:
            changed = [
                row for unit_id, row in sorted(current.items()) if self._units.get(unit_id) != row
            ]
            if changed:
                messages.append({"type": "delta", "tick": world.tick, "units": changed})
        last_event_tick = self._last_event_tick
        for event in world.events:
            if event.tick > last_event_tick:
                self._last_event_tick = max(self._last_event_tick, event.tick)
                if _event_visible(event, side=self._side, view=self._view):
                    messages.append(event_message(event))
        self._units = current
        return messages

    def final(self, world: WorldState) -> dict[str, Any]:
        """종료 시 마지막 전체 상태. 스크러빙 기준점이 된다."""
        return self._state(world)


def delta_every_ticks() -> int:
    return DELTA_EVERY_TICKS
