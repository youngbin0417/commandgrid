"""지도 정적 정보 — 지형·목표·보급로·공역 (SPEC §7.1 L0~L2, L5).

화면은 매 틱 바뀌는 상태(`state`)와 한 번만 받는 지도(`map`)를 나눠 받는다. 지형은 시나리오
데이터이고, 웹은 그리기만 한다(N-18). 지형대 계수(`BAND_EFFECTS`)는 여기 넣지 않는다 — 화면이
규칙을 계산하지 않게 하려는 것이다. 필요한 표시는 서버가 값으로 준다.
"""

from __future__ import annotations

from typing import Any

from ..core.ids import GRID_H, GRID_W, SECTOR_M, TICK_MS
from ..core.world import WorldState
from .ws import objective_rows, sector_row


def terrain_payload(world: WorldState) -> dict[str, Any]:
    terrain = world.terrain
    cells = [
        {
            "band": cell.band,
            "elevation": cell.elevation,
            "road": cell.road,
            "passable": cell.passable,
            "supply_node": cell.supply_node,
        }
        for cell in terrain.cells
    ]
    return {
        "width": terrain.width,
        "height": terrain.height,
        "cells": cells,
        "bands": sorted({cell.band for cell in terrain.cells}),
        "max_elevation": max(cell.elevation for cell in terrain.cells),
        "hash": terrain.static_hash(),
    }


def supply_payload(world: WorldState) -> list[dict[str, Any]]:
    return [
        {
            "route_id": route.route_id,
            "side": route.side,
            "mode": route.mode,
            "origin": sector_row(route.origin),
            "destination": sector_row(route.destination),
            "segments": [
                {
                    "segment_id": segment.segment_id,
                    "a": sector_row(segment.a),
                    "b": sector_row(segment.b),
                    "capacity": segment.capacity,
                }
                for segment in route.segments
            ],
        }
        for route in sorted(world.supply, key=lambda r: (r.side, r.route_id))
    ]


def airspace_payload(world: WorldState) -> list[dict[str, Any]]:
    return [
        {"sector": sector_row(cell.sector), "control": cell.control}
        for cell in sorted(world.airspace, key=lambda c: (c.sector.x, c.sector.y))
    ]


def map_payload(world: WorldState) -> dict[str, Any]:
    """한 매치의 정적 지도. 틱이 바뀌어도 내용이 같다(지형·목표 위치·보급로 형상·공역)."""
    return {
        "match_id": world.match_id,
        "scenario_id": world.scenario_id,
        "seed": world.seed,
        "protocol_version": world.protocol_version,
        "static_context_id": world.static_context_id(),
        "grid": {"width": GRID_W, "height": GRID_H, "sector_m": SECTOR_M},
        "tick_ms": TICK_MS,
        "time_limit_ticks": world.time_limit_ticks,
        "beachhead_ticks": world.beachhead_ticks,
        "terrain": terrain_payload(world),
        "objectives": objective_rows(world),
        "supply": supply_payload(world),
        "airspace": airspace_payload(world),
    }
