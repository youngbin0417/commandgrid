"""WebSocket 스트림 메시지 — 전체 상태 1 Hz, 델타 10 Hz, 이벤트 (SPEC §7.3).

관전자는 서버 상태를 **읽기만** 한다. 클라이언트가 규칙을 계산하지 않으므로 서버와 화면이
어긋날 수 없다(N-18). 메시지는 틱 번호로만 진행하므로 8배속·가속 모드에서도 같은 순서다.
"""

from __future__ import annotations

from typing import Any

from ..core.ids import Side
from ..core.snapshot import build_snapshot
from ..core.units import Unit
from ..core.world import WorldState

#: 전체 상태 주기(틱). 1틱 = 100 ms이므로 100틱 = 1초다.
STATE_EVERY_TICKS: int = 100
#: 델타 주기(틱). 1틱 = 10 Hz.
DELTA_EVERY_TICKS: int = 1

UnitState = tuple[int, int, int, int, int, str, str]


def sector_row(sector: Any) -> list[int]:
    return [sector.x, sector.y]


def unit_rows(world: WorldState) -> list[dict[str, Any]]:
    return [
        {
            "unit_id": unit.unit_id,
            "side": unit.side,
            "kind": unit.kind,
            "sector": sector_row(unit.sector),
            "strength": unit.strength,
            "morale": unit.morale,
            "ammo": unit.ammo,
            "comms": unit.comms,
            "task": unit.task,
        }
        for unit in sorted(world.units, key=lambda u: u.unit_id)
    ]


def _unit_state(unit: Unit) -> UnitState:
    return (
        unit.sector.x,
        unit.sector.y,
        unit.strength,
        unit.morale,
        unit.ammo,
        unit.comms,
        unit.task,
    )


def _states(world: WorldState) -> dict[str, UnitState]:
    return {unit.unit_id: _unit_state(unit) for unit in world.units}


def state_message(world: WorldState, *, side: Side = "BLUE") -> dict[str, Any]:
    """전체 상태. 접촉은 요청한 진영이 실제로 아는 것만 담는다(정보 비대칭 유지)."""
    contacts = build_snapshot(world, side, "COMMANDER").contacts
    return {
        "type": "state",
        "match_id": world.match_id,
        "tick": world.tick,
        "phase": world.phase,
        "winner": world.winner,
        "score": {"BLUE": world.score("BLUE"), "RED": world.score("RED")},
        "units": unit_rows(world),
        "contacts": [
            {
                "owner": side,
                "track_id": contact.track_id,
                "sector": sector_row(contact.sector_estimate),
                "uncertainty": contact.uncertainty,
                "confidence": contact.confidence,
                "age_ticks": contact.age_ticks,
            }
            for contact in contacts
        ],
        "supply": [
            {
                "side": route.side,
                "route_id": route.route_id,
                "mode": route.mode,
                "status": route.status,
                "throughput": route.throughput,
                "uptime_ratio_milli": min(1000, route.uptime_ticks * 1000 // max(1, world.tick)),
            }
            for route in sorted(world.supply, key=lambda r: r.side)
        ],
        "human_controlled": sorted(lock.unit_id for lock in world.human_locks),
    }


def event_message(event: Any) -> dict[str, Any]:
    return {
        "type": "event",
        "tick": event.tick,
        "kind": event.kind,
        "side": event.side,
        "sector": None if event.sector is None else sector_row(event.sector),
        "summary": event.summary,
    }


class StreamSession:
    """연결 하나의 진행 상태. 같은 틱을 두 번 보내지 않고, 바뀐 부대만 델타로 보낸다."""

    def __init__(self, *, side: Side = "BLUE") -> None:
        self._side = side
        self._units: dict[str, UnitState] = {}
        self._last_state_tick = -1
        self._last_event_tick = -1
        self._sent_tick = -1

    def pull(self, world: WorldState) -> list[dict[str, Any]]:
        """이번 폴링에서 보낼 메시지들. 틱이 그대로면 빈 목록."""
        if world.tick == self._sent_tick:
            return []
        self._sent_tick = world.tick
        messages: list[dict[str, Any]] = []
        current = _states(world)
        full = self._last_state_tick < 0 or world.tick - self._last_state_tick >= STATE_EVERY_TICKS
        if full:
            messages.append(state_message(world, side=self._side))
            self._last_state_tick = world.tick
        else:
            changed = [
                {
                    "unit_id": unit_id,
                    "sector": [state[0], state[1]],
                    "strength": state[2],
                    "morale": state[3],
                    "ammo": state[4],
                    "comms": state[5],
                    "task": state[6],
                }
                for unit_id, state in sorted(current.items())
                if self._units.get(unit_id) != state
            ]
            if changed:
                messages.append({"type": "delta", "tick": world.tick, "units": changed})
        for event in world.events:
            if event.tick > self._last_event_tick:
                messages.append(event_message(event))
                self._last_event_tick = max(self._last_event_tick, event.tick)
        self._units = current
        return messages

    def final(self, world: WorldState) -> dict[str, Any]:
        """종료 시 마지막 전체 상태. 스크러빙 기준점이 된다."""
        return state_message(world, side=self._side)


def delta_every_ticks() -> int:
    return DELTA_EVERY_TICKS
