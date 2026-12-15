"""단위: 웹이 그릴 수 있는 상태 페이로드 — 목표·보급 구간·소티·위협권·시점 (SPEC §7.1, §7.3)."""

from __future__ import annotations

from commandgrid.scenarios import build_beachhead_scenario
from commandgrid.server.map_api import map_payload
from commandgrid.server.ws import StreamSession, state_message


def test_state_carries_layers_the_canvas_draws() -> None:
    world = build_beachhead_scenario()
    state = state_message(world, side="BLUE")

    assert [objective["label"] for objective in state["objectives"]] == ["A", "B"]
    assert {objective["objective_id"] for objective in state["objectives"]} == {
        "OBJ-BH-01",
        "OBJ-RG-02",
    }
    assert state["supply"][0]["segments"], "MSR geometry is needed to draw the route"
    assert {segment["segment_id"] for segment in state["supply"][0]["segments"]} == {
        "seg-lz-a",
        "seg-lz-b",
    }
    assert {sortie["role"] for sortie in state["sorties"]} == {"AEW"}
    assert state["jammers"][0]["radius"] == 4
    assert state["threat_rings"], "SAM rings are computed by the server, not the client"
    assert state["time_limit_ticks"] == 27_000
    assert state["view"] == "spectator"


def test_units_carry_bars_and_lock_state() -> None:
    world = build_beachhead_scenario()
    state = state_message(world, side="BLUE")
    unit = next(row for row in state["units"] if row["unit_id"] == "BLU-INF-101")
    assert {"strength", "morale", "ammo", "fuel", "suppression"} <= set(unit)
    assert unit["name"] == "1중대"
    assert unit["control"] == "AI"
    assert unit["kind"] == "INFANTRY"


def test_fog_view_hides_enemy_forces() -> None:
    world = build_beachhead_scenario()
    fog = state_message(world, side="BLUE", view="fog")
    assert {row["side"] for row in fog["units"]} == {"BLUE"}
    assert all(route["side"] == "BLUE" for route in fog["supply"])
    assert all(sortie["side"] == "BLUE" for sortie in fog["sorties"])
    assert all(jammer["side"] == "BLUE" for jammer in fog["jammers"])

    spectator = state_message(world, side="BLUE", view="spectator")
    assert {row["side"] for row in spectator["units"]} == {"BLUE", "RED"}


def test_fog_deltas_only_include_own_units() -> None:
    world = build_beachhead_scenario()
    session = StreamSession(side="BLUE", view="fog")
    session.pull(world)
    moved = world.model_copy(
        update={
            "tick": 1,
            "units": tuple(
                unit.model_copy(update={"sector": unit.sector.model_copy(update={"x": 5})})
                if unit.unit_id in ("BLU-INF-101", "RED-INF-201")
                else unit
                for unit in world.units
            ),
        }
    )
    delta = next(message for message in session.pull(moved) if message["type"] == "delta")
    assert [row["unit_id"] for row in delta["units"]] == ["BLU-INF-101"]


def test_map_payload_describes_terrain_and_objectives() -> None:
    world = build_beachhead_scenario()
    payload = map_payload(world)

    assert payload["grid"] == {"width": 32, "height": 20, "sector_m": 500}
    terrain = payload["terrain"]
    assert len(terrain["cells"]) == 32 * 20
    assert terrain["bands"] == ["COASTAL", "RIDGE", "VALLEY_ROAD"]
    assert terrain["max_elevation"] == 3
    assert terrain["cells"][0]["passable"] is False, "x<2 is sea"
    assert terrain["cells"][9 * 32 + 10]["road"] is True, "VALLEY_ROAD at y=9 is MSR"
    assert [objective["label"] for objective in payload["objectives"]] == ["A", "B"]
    assert payload["supply"][0]["segments"][0]["capacity"] == 900
    assert payload["airspace"] and payload["tick_ms"] == 100
