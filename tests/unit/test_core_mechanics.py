"""core 사거리·관측자·항공 계약 단위 테스트 — 이번 수정이 연 규칙의 회귀 방어선.

- 재밍 사거리(온톨로지 `JAMMING`): EW 부대는 6 sector 안의 섹터만 재밍한다.
- 함포 사거리(온톨로지 `WPN-NAVAL-GUN`)·관측자(`spotter_id`): 해안선 밖 표적과 볼 수 없는
  관측자는 거부된다.
- 관측 판정(`sector_visible`)은 지상 관측과 함포 관측자가 같은 함수를 쓴다.
- SAM/CAP 교전 상수와 SEAD 제압은 순수 함수로 고정한다.
"""

from __future__ import annotations

from typing import Any

import pytest

from commandgrid.core.air import (
    CAP_INTERCEPT_RANGE,
    CAP_KILL_MILLE,
    CAP_TARGET_ROLES,
    SAM_ENGAGE_RANGE,
    SAM_HIT_MILLE,
    SAM_KILL_MILLE,
    SAM_SUPPRESSED_HIT_MILLE,
    SAM_SUPPRESSED_KILL_MILLE,
    Sortie,
    sam_chances,
    sam_suppressed,
    sortie_downed,
    sortie_hit,
)
from commandgrid.core.bake import bake
from commandgrid.core.ids import sector
from commandgrid.core.orders import (
    JamOrder,
    NavalGunfireOrder,
    OrderContext,
    validate_order,
)
from commandgrid.core.snapshot import update_contacts
from commandgrid.core.units import naval_in_range, sector_visible
from commandgrid.scenarios import DEFAULT_CATALOG


def _ctx(world: Any, *, with_terrain: bool = True) -> OrderContext:
    return OrderContext(
        side="BLUE",
        phase=world.phase,
        tick=world.tick,
        units=world.units,
        formations=world.formations,
        human_locks=world.human_locks,
        naval_rounds=world.naval_rounds,
        air_pool=world.air_pool("BLUE"),
        terrain=world.terrain if with_terrain else None,
        ontology=world.ontology,
    )


def _jam(target: Any, *, unit_id: str = "BLU-EW-101") -> JamOrder:
    return JamOrder(
        order_id="ord-000010-100",
        side="BLUE",
        issuer="BATTALION",
        formation_id="BLU-FMN-01",
        issued_at_tick=10,
        expires_at_tick=200,
        unit_id=unit_id,
        target=target,
        duration_ticks=200,
    )


def _naval(target: Any, **extra: Any) -> NavalGunfireOrder:
    return NavalGunfireOrder(
        order_id="ord-000010-200",
        side="BLUE",
        issuer="COMMANDER",
        issued_at_tick=10,
        expires_at_tick=200,
        target=target,
        rounds=2,
        **extra,
    )


# --- 재밍 사거리 ---------------------------------------------------------------


def test_jam_range_is_six_sectors() -> None:
    catalog = DEFAULT_CATALOG
    assert catalog.range_for("EW", "JAMMING") == 6
    assert catalog.range_for("ARTILLERY", "INDIRECT_FIRE") == 8
    # 재밍 사거리가 포병 사거리를 대신하지 않는다 — 능력이 다르면 사거리도 다르다
    assert not catalog.has_capability("EW", "INDIRECT_FIRE")


def test_jam_order_within_range_accepted(world: Any) -> None:
    ew = world.unit("BLU-EW-101")  # (5, 11)
    reach = world.ontology.range_for("EW", "JAMMING")
    order = _jam(sector(ew.sector.x + reach, ew.sector.y))
    verdict = validate_order(_ctx(world), order)
    assert verdict.accepted, verdict.reason


def test_jam_order_one_sector_past_range_rejected(world: Any) -> None:
    ew = world.unit("BLU-EW-101")
    reach = world.ontology.range_for("EW", "JAMMING")
    order = _jam(sector(ew.sector.x + reach + 1, ew.sector.y))
    verdict = validate_order(_ctx(world), order)
    assert verdict.reason == "OUT_OF_RANGE"
    assert verdict.retryable is False


def test_jam_order_at_red_objective_rejected(world: Any) -> None:
    """예전에는 EW 부대가 (5,11)에 있어도 (22,9)에 재밍을 걸 수 있었다."""
    order = _jam(sector(22, 9))
    assert validate_order(_ctx(world), order).reason == "OUT_OF_RANGE"


def test_jam_order_from_non_ew_unit_rejected(world: Any) -> None:
    order = _jam(sector(4, 9), unit_id="BLU-INF-101")
    assert validate_order(_ctx(world), order).reason == "WRONG_PLATFORM"


# --- 함포 사거리 ---------------------------------------------------------------


def test_naval_range_covers_the_beachhead_not_the_ridge() -> None:
    baked = bake(DEFAULT_CATALOG)
    assert baked.naval_range() == 8
    assert naval_in_range(sector(4, 9), baked)  # 교두보
    assert naval_in_range(sector(9, 9), baked)  # 해안선에서 딱 사거리
    assert not naval_in_range(sector(10, 9), baked)
    assert not naval_in_range(sector(22, 9), baked)  # 342 고지


def test_naval_gunfire_on_inland_target_rejected(world: Any) -> None:
    verdict = validate_order(_ctx(world), _naval(sector(22, 9)))
    assert verdict.reason == "OUT_OF_RANGE"


def test_naval_gunfire_on_beachhead_accepted(world: Any) -> None:
    verdict = validate_order(_ctx(world), _naval(sector(4, 9)))
    assert verdict.accepted, verdict.reason


def test_naval_gunfire_spotter_must_exist_and_be_ours(world: Any) -> None:
    enemy = _naval(sector(4, 9), spotter_id="RED-INF-201")
    assert validate_order(_ctx(world), enemy).reason == "UNKNOWN_UNIT"
    missing = _naval(sector(4, 9), spotter_id="BLU-REC-999")
    assert validate_order(_ctx(world), missing).reason == "UNKNOWN_UNIT"


def test_naval_gunfire_spotter_must_be_alive(world: Any) -> None:
    dead = world.model_copy(
        update={
            "units": tuple(
                u.model_copy(update={"strength": 0}) if u.unit_id == "BLU-REC-101" else u
                for u in world.units
            )
        }
    )
    verdict = validate_order(_ctx(dead), _naval(sector(4, 9), spotter_id="BLU-REC-101"))
    assert verdict.reason == "NOT_COMBAT_EFFECTIVE"


def test_naval_gunfire_spotter_must_have_a_link(world: Any) -> None:
    silent = world.model_copy(
        update={
            "units": tuple(
                u.model_copy(update={"comms": "SEVERED"}) if u.unit_id == "BLU-REC-101" else u
                for u in world.units
            )
        }
    )
    verdict = validate_order(_ctx(silent), _naval(sector(4, 9), spotter_id="BLU-REC-101"))
    assert verdict.reason == "COMMS_SEVERED"
    assert verdict.retryable is True


def test_naval_gunfire_spotter_must_see_the_target(world: Any) -> None:
    """관측 부대가 사거리 밖이면 함포는 쏘지 않는다 — '보이지 않는 곳에 쏘는 일'을 막는다."""
    verdict = validate_order(
        _ctx(world),
        _naval(sector(9, 9), spotter_id="BLU-SUP-101"),  # (3,7)에서 6 sector
    )
    assert verdict.reason == "NO_OBSERVER"
    assert verdict.retryable is True


def test_naval_gunfire_spotter_without_terrain_uses_distance_only(world: Any) -> None:
    """지형이 없는 최소 컨텍스트에서도 관측 거리는 강제된다."""
    near = _naval(sector(4, 9), spotter_id="BLU-REC-101")
    assert validate_order(_ctx(world, with_terrain=False), near).accepted
    far = _naval(sector(9, 9), spotter_id="BLU-SUP-101")
    assert validate_order(_ctx(world, with_terrain=False), far).reason == "NO_OBSERVER"


def test_naval_gunfire_spotter_with_line_of_sight_accepted(world: Any) -> None:
    order = _naval(sector(4, 9), spotter_id="BLU-REC-101")
    assert validate_order(_ctx(world), order).accepted


# --- 관측 판정 ---------------------------------------------------------------


def test_sector_visible_respects_sensor_range(world: Any) -> None:
    recon = world.unit("BLU-REC-101")  # (5,7), 관측 4
    baked = world.baked
    assert sector_visible(recon, sector(5, 9), baked, world.terrain)
    assert not sector_visible(recon, sector(5, 14), baked, world.terrain)
    assert not sector_visible(recon, sector(20, 7), baked, world.terrain)
    # 지형이 없으면 거리만 본다(최소 컨텍스트).
    assert sector_visible(recon, sector(5, 9), baked, None)
    assert not sector_visible(recon, sector(5, 14), baked, None)


def test_sector_visible_and_ground_contacts_agree(world: Any) -> None:
    """지상 접촉 갱신이 쓰는 관측 규칙과 같은 함수여야 한다(§4.4)."""
    near = world.model_copy(
        update={
            "units": tuple(
                u.model_copy(update={"sector": sector(6, 9)}) if u.unit_id == "RED-INF-201" else u
                for u in world.units
            )
        }
    )
    contacts = update_contacts(near)
    assert any(c.enemy_unit_id == "RED-INF-201" for c in contacts)
    far = world.model_copy(
        update={
            "units": tuple(
                u.model_copy(update={"sector": sector(24, 9)}) if u.unit_id == "RED-INF-201" else u
                for u in world.units
            )
        }
    )
    assert not any(c.enemy_unit_id == "RED-INF-201" for c in update_contacts(far))


# --- SAM / CAP 교전 상수와 순수 함수 ------------------------------------------


def test_sam_and_cap_engagement_ranges_match_sensors() -> None:
    assert SAM_ENGAGE_RANGE == 4
    assert CAP_INTERCEPT_RANGE == 3


def test_sam_chances_drop_under_sead_suppression() -> None:
    normal = sam_chances(False)
    suppressed = sam_chances(True)
    assert normal == (SAM_KILL_MILLE, SAM_HIT_MILLE)
    assert suppressed == (SAM_SUPPRESSED_KILL_MILLE, SAM_SUPPRESSED_HIT_MILLE)
    assert suppressed[0] < normal[0]
    assert suppressed[1] < normal[1]


def test_cap_does_not_intercept_enemy_cap() -> None:
    assert "ISR" in CAP_TARGET_ROLES
    assert "AEW" in CAP_TARGET_ROLES
    assert "CAS" in CAP_TARGET_ROLES
    assert "CAP" not in CAP_TARGET_ROLES
    assert CAP_KILL_MILLE > 0


def _sortie(**overrides: Any) -> Sortie:
    base: dict[str, Any] = {
        "sortie_id": "BLU-AIR-002",
        "side": "BLUE",
        "role": "ISR",
        "sector": sector(22, 11),
        "fuel": 600,
    }
    return Sortie(**{**base, **overrides})


def test_sam_suppressed_only_by_live_enemy_sead_in_range() -> None:
    sam_sector = sector(22, 11)
    sead = _sortie(sortie_id="BLU-AIR-020", role="CAP", sector=sector(21, 11), mission="SEAD")
    assert sam_suppressed((sead,), sam_side="RED", sector=sam_sector)
    # 같은 편 SEAD는 제압이 아니다.
    assert not sam_suppressed(
        (sead.model_copy(update={"side": "RED"}),), sam_side="RED", sector=sam_sector
    )
    # 사거리 밖·RTB·다른 임무는 제압이 아니다.
    far = sead.model_copy(update={"sector": sector(10, 11)})
    assert not sam_suppressed((far,), sam_side="RED", sector=sam_sector)
    rtb = sead.model_copy(update={"state": "RTB"})
    assert not sam_suppressed((rtb,), sam_side="RED", sector=sam_sector)
    strike = sead.model_copy(update={"mission": "CAS"})
    assert not sam_suppressed((strike,), sam_side="RED", sector=sam_sector)


def test_sortie_hit_returns_to_base_and_can_no_longer_be_engaged() -> None:
    hit = sortie_hit(_sortie(fuel=400))
    assert hit.state == "RTB"
    assert hit.fuel == 300
    assert hit.effective is False


def test_sortie_downed_is_lost() -> None:
    downed = sortie_downed(_sortie())
    assert downed.state == "LOST"
    assert downed.fuel == 0
    assert downed.effective is False


@pytest.mark.parametrize("role", CAP_TARGET_ROLES)
def test_cap_target_roles_are_aircraft_roles(role: str) -> None:
    assert role in ("ISR", "AEW", "CAS")
