"""단위: WebSocket 메시지 — 전체 상태 1 Hz·델타 10 Hz·이벤트 1회 (SPEC §7.3)."""

from __future__ import annotations

import pytest

from commandgrid.core.world import Event
from commandgrid.scenarios import build_beachhead_scenario
from commandgrid.server.ws import StreamSession, state_message


def test_first_pull_is_full_state_then_deltas() -> None:
    world = build_beachhead_scenario()
    session = StreamSession(side="BLUE")
    first = session.pull(world)
    assert first[0]["type"] == "state"
    assert first[0]["tick"] == 0
    assert first[0]["score"] == {"BLUE": 0, "RED": 0}
    assert first[0]["contacts"] == []
    assert {unit["side"] for unit in first[0]["units"]} == {"BLUE", "RED"}

    moved = world.model_copy(
        update={
            "tick": 1,
            "units": tuple(
                unit.model_copy(update={"strength": unit.strength - 10})
                if unit.unit_id == "BLU-INF-101"
                else unit
                for unit in world.units
            ),
        }
    )
    second = session.pull(moved)
    deltas = [message for message in second if message["type"] == "delta"]
    assert deltas and deltas[0]["tick"] == 1
    assert [row["unit_id"] for row in deltas[0]["units"]] == ["BLU-INF-101"]
    assert deltas[0]["units"][0]["strength"] == 990


def test_state_is_resent_every_100_ticks() -> None:
    world = build_beachhead_scenario()
    session = StreamSession()
    session.pull(world)
    assert [m["type"] for m in session.pull(_moved(world, tick=1))] == ["delta"]
    assert session.pull(_moved(world, tick=100))[0]["type"] == "state"


def _moved(world, *, tick: int):
    """]틱만 밀고 한 부대를 바꿔 델타를 만든다."""
    return world.model_copy(
        update={
            "tick": tick,
            "units": tuple(
                unit.model_copy(update={"ammo": max(0, unit.ammo - 1)})
                if unit.unit_id == "BLU-SUP-101"
                else unit
                for unit in world.units
            ),
        }
    )


def test_same_tick_is_not_sent_twice() -> None:
    world = build_beachhead_scenario()
    session = StreamSession()
    session.pull(world)
    assert session.pull(world) == []


def test_events_are_sent_once() -> None:
    world = build_beachhead_scenario()
    session = StreamSession()
    session.pull(world)
    events = list(world.events)
    event = Event(event_id="evt-000001-0000", tick=1, kind="CONTACT", side="BLUE", summary="c")
    with_event = world.model_copy(update={"tick": 1, "events": (*events, event)})
    messages = session.pull(with_event)
    assert [m["kind"] for m in messages if m["type"] == "event"] == ["CONTACT"]
    session.pull(with_event.model_copy(update={"tick": 2}))
    again = session.pull(with_event.model_copy(update={"tick": 2}))
    assert [m for m in again if m["type"] == "event"] == []


def test_contacts_are_fog_of_war_scoped() -> None:
    world = build_beachhead_scenario()
    state = state_message(world, side="BLUE")
    assert all(contact["owner"] == "BLUE" for contact in state["contacts"])
    assert state["human_controlled"] == []


@pytest.mark.parametrize("side", ["BLUE", "RED"])
def test_fog_events_hide_the_other_side(side: str) -> None:
    """fog 세션은 자기 진영·중립 이벤트만 받고 상대 이벤트의 섹터·요약을 받지 못한다(#31)."""
    enemy = "RED" if side == "BLUE" else "BLUE"
    world = build_beachhead_scenario()
    session = StreamSession(side=side, view="fog")
    session.pull(world)
    events = list(world.events)
    own = Event(event_id="evt-000001-0000", tick=1, kind="CONTACT", side=side, summary="own")
    hostile = Event(
        event_id="evt-000001-0001",
        tick=1,
        kind="ENGAGEMENT",
        side=enemy,
        sector=world.units[0].sector,
        summary="artillery 12 rounds",
        magnitude=12,
    )
    neutral = Event(event_id="evt-000001-0002", tick=1, kind="PHASE_CHANGED", summary="phase")
    with_event = world.model_copy(update={"tick": 1, "events": (*events, own, hostile, neutral)})
    messages = session.pull(with_event)
    delivered = [m for m in messages if m["type"] == "event"]
    assert [m["event_id"] for m in delivered] == [own.event_id, neutral.event_id]
    assert all(m["side"] != enemy for m in delivered)
