"""통합: 소티·SAM·CAP 이 엔진에서 실제로 도는지 (SPEC §2.5, §4.6).

이 파일은 "명령이 수락됐다"가 아니라 **세계가 바뀌었다**를 검증한다.
출격한 소티가 `world.sorties`에 들어가 AEW 중계·정찰 시야·연료·RTB를 움직이고,
지상 SAM과 CAP이 적 소티를 실제로 격추·축출하는지 본다.
"""

from __future__ import annotations

from typing import Any

from commandgrid.agents import RuleBotAdapter
from commandgrid.core.air import FUEL_RTB_THRESHOLD, Sortie
from commandgrid.core.balance import BASELINE
from commandgrid.core.comms import Jammer
from commandgrid.core.ids import sector
from commandgrid.core.orders import SortieOrder
from commandgrid.core.snapshot import build_snapshot, merge_contacts, update_contacts
from commandgrid.core.tick import step
from commandgrid.scenarios import build_beachhead_scenario


def _order(side: str, role: str, at: Any, *, mission: str = "STATION") -> SortieOrder:
    return SortieOrder(
        order_id="ord-000000-900",
        side=side,
        issuer="COMMANDER",
        issued_at_tick=0,
        expires_at_tick=60,
        role=role,  # type: ignore[arg-type]
        sector=at,
        mission=mission,  # type: ignore[arg-type]
    )


def _sortie(sortie_id: str, side: str, role: str, at: Any, **extra: Any) -> Sortie:
    return Sortie(
        sortie_id=sortie_id,
        side=side,
        role=role,  # type: ignore[arg-type]
        sector=at,
        **extra,
    )


def _with_sorties(world: Any, sorties: tuple[Sortie, ...]) -> Any:
    return world.model_copy(update={"sorties": (*world.sorties, *sorties)})


def _run(world: Any, ticks: int) -> Any:
    for _ in range(ticks):
        world = step(world, [])
    return world


# --- 1. SortieOrder → world.sorties -------------------------------------------


def test_sortie_order_lands_in_world_state(world: Any) -> None:
    before = {s.sortie_id for s in world.sorties}
    after = step(world, [_order("BLUE", "ISR", sector(12, 9), mission="RECON")])
    created = [s for s in after.sorties if s.sortie_id not in before]
    assert len(after.sorties) == len(world.sorties) + 1
    assert [s.role for s in created] == ["ISR"]
    assert created[0].state == "ON_STATION"
    assert created[0].sector == sector(12, 9)
    assert created[0].side == "BLUE"


def test_sortie_order_spends_airframe_budget(world: Any) -> None:
    pool_before = world.air_pool("BLUE")
    assert pool_before is not None
    after = step(world, [_order("BLUE", "CAS", sector(12, 9), mission="CAS")])
    pool_after = after.air_pool("BLUE")
    assert pool_after is not None
    assert pool_after.available("CAS") == pool_before.available("CAS") - 1


def test_launched_aew_relays_comms_for_a_jammed_unit(world: Any) -> None:
    """AEW 격추 = 지상 통신 두절의 반대 방향: 출격하면 재밍 아래 부대가 회복된다."""
    aew_off = world.model_copy(
        update={
            "balance": BASELINE,  # 재밍 세기를 그대로 반영(jam_scale 1000)
            "sorties": tuple(s for s in world.sorties if s.side != "BLUE"),
            "jammers": (
                *world.jammers,
                Jammer(
                    jammer_id="RED-EW-202",
                    side="RED",
                    sector=sector(8, 9),
                    radius=4,
                    strength=1000,
                ),
            ),
        }
    )
    without = step(aew_off, [])
    assert without.unit("BLU-INF-102").comms == "SEVERED"

    with_aew = step(aew_off, [_order("BLUE", "AEW", sector(6, 6))])
    assert with_aew.unit("BLU-INF-102").comms == "DEGRADED"
    assert any(s.role == "AEW" and s.side == "BLUE" for s in with_aew.sorties)


def test_launched_isr_reveals_enemy_units(world: Any) -> None:
    """출격한 정찰기가 없으면 접촉이 없고, 있으면 적이 접촉 기억에 들어온다."""
    assert not [c for c in update_contacts(world) if c.observer_side == "BLUE"]
    scouted = step(world, [_order("BLUE", "ISR", sector(22, 9), mission="RECON")])
    contacts = merge_contacts((), update_contacts(scouted), scouted.tick)
    seen = {c.enemy_unit_id for c in contacts if c.observer_side == "BLUE"}
    assert "RED-INF-201" in seen
    snapshot = build_snapshot(
        scouted.model_copy(update={"contact_memory": contacts}), "BLUE", "BATTALION"
    )
    assert snapshot.contacts
    assert all(not hasattr(c, "strength") for c in snapshot.contacts)


def test_sortie_burns_fuel_and_returns_to_base(world: Any) -> None:
    flying = _run(world, 749)
    aew = next(s for s in flying.sorties if s.sortie_id == "BLU-AIR-001")
    assert aew.fuel == FUEL_RTB_THRESHOLD + 1
    assert aew.state == "ON_STATION"

    landed = step(flying, [])
    aew = next(s for s in landed.sorties if s.sortie_id == "BLU-AIR-001")
    assert aew.fuel == FUEL_RTB_THRESHOLD
    assert aew.state == "RTB"
    assert aew.effective is False


# --- 2. SAM 대공 교전 ----------------------------------------------------------


def _sam_targets_world() -> Any:
    base = build_beachhead_scenario(seed=7)
    flight = tuple(
        _sortie(f"BLU-AIR-{index + 2:03d}", "BLUE", "ISR", sector(22, 11)) for index in range(6)
    )
    return _with_sorties(base, flight)


def test_sam_engages_enemy_sorties_in_range(world: Any) -> None:
    sam_world = _sam_targets_world()
    after = _run(sam_world, 200)

    states = {s.sortie_id: s.state for s in after.sorties if s.side == "BLUE" and s.role == "ISR"}
    assert set(states.values()) <= {"LOST", "RTB"}
    assert "LOST" in states.values()
    assert "RTB" in states.values()

    # 격추는 SORTIE_LOST, 피격(RTB)은 AIR_CONTACT 로 남는다.
    losses = [e for e in after.events if e.kind == "SORTIE_LOST"]
    assert len([sid for sid, state in states.items() if state == "LOST"]) == len(losses)
    assert all(e.side == "BLUE" for e in losses)
    assert any(e.kind == "AIR_CONTACT" for e in after.events)

    sam = after.unit("RED-SAM-201")
    assert sam.ammo < 800  # 교전한 틱마다 발사 1발
    assert sam.rounds_fired > 0


def test_sortie_outside_sam_range_is_untouched(world: Any) -> None:
    """적 SAM 사거리(4) 밖에 머문 소티는 교전당하지 않는다."""
    base = build_beachhead_scenario(seed=7)
    safe = _with_sorties(base, (_sortie("BLU-AIR-002", "BLUE", "ISR", sector(12, 9)),))
    after = _run(safe, 200)
    sortie = next(s for s in after.sorties if s.sortie_id == "BLU-AIR-002")
    assert sortie.state == "ON_STATION"
    assert sortie.fuel == 800  # 200틱 연료 소모만
    assert after.unit("RED-SAM-201").ammo == 800


def test_sead_sortie_suppresses_sam(world: Any) -> None:
    """적 SEAD 소티가 SAM 사거리 안에 있으면 SAM이 덜 잡는다(제압 보너스)."""
    plain = _run(_sam_targets_world(), 400)
    sead_world = _with_sorties(
        build_beachhead_scenario(seed=7),
        (
            *(
                _sortie(f"BLU-AIR-{index + 2:03d}", "BLUE", "ISR", sector(22, 11))
                for index in range(6)
            ),
            _sortie("BLU-AIR-020", "BLUE", "CAP", sector(21, 11), mission="SEAD"),
        ),
    )
    suppressed = _run(sead_world, 400)

    def on_station(world_state: Any) -> int:
        return sum(
            1
            for s in world_state.sorties
            if s.side == "BLUE" and s.role == "ISR" and s.state == "ON_STATION"
        )

    assert on_station(suppressed) > on_station(plain)


# --- 3. CAP 요격 --------------------------------------------------------------


def test_cap_intercepts_enemy_aircraft_and_counts_kills(world: Any) -> None:
    base = build_beachhead_scenario(seed=7)
    contest = _with_sorties(
        base,
        (
            *(
                _sortie(f"RED-AIR-{index + 2:03d}", "RED", "CAP", sector(12, 9))
                for index in range(4)
            ),
            *(
                _sortie(f"BLU-AIR-{index + 2:03d}", "BLUE", "ISR", sector(12, 9))
                for index in range(6)
            ),
        ),
    )
    after = _run(contest, 300)
    kills = sum(s.kills for s in after.sorties if s.side == "RED" and s.role == "CAP")
    blue_losses = [
        e
        for e in after.events
        if e.kind == "SORTIE_LOST" and e.side == "BLUE" and "CAP" in e.summary
    ]
    assert kills > 0
    assert kills == len(blue_losses)


def test_cap_does_not_intercept_enemy_cap(world: Any) -> None:
    base = build_beachhead_scenario(seed=7)
    duel = _with_sorties(
        base,
        (
            _sortie("RED-AIR-010", "RED", "CAP", sector(12, 9)),
            _sortie("BLU-AIR-010", "BLUE", "CAP", sector(12, 9)),
        ),
    )
    after = _run(duel, 120)
    states = {s.sortie_id: s.state for s in after.sorties}
    assert states["RED-AIR-010"] == "ON_STATION"
    assert states["BLU-AIR-010"] == "ON_STATION"
    assert after.events == ()


# --- 4. 결정론 ----------------------------------------------------------------


def test_air_engagement_is_deterministic() -> None:
    def run(seed: int) -> str:
        base = build_beachhead_scenario(seed=seed)
        world = _with_sorties(base, (_sortie("BLU-AIR-002", "BLUE", "ISR", sector(22, 11)),))
        return _run(world, 300).state_hash()

    assert run(7) == run(7)
    assert run(7) != run(11)


def test_rulebot_match_still_completes_with_air_combat() -> None:
    """항공 교전이 들어와도 룰봇 매치는 완주하고 같은 시드는 같은 해시다."""
    from commandgrid.core.tick import run_ticks

    def play() -> tuple[str, str | None]:
        final, _ = run_ticks(
            build_beachhead_scenario(seed=7),
            {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")},
            27_000,
        )
        assert final.phase == "ENDED"
        return final.state_hash(), final.winner

    assert play() == play()
