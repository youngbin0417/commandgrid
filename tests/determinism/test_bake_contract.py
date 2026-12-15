"""bake 계약 — 카탈로그의 순수 함수, 지문(`bake_hash`)의 안정성과 민감도 (R-17).

bake가 카탈로그와 어긋나면 엔진 수치가 **조용히** 달라진다. 그래서 세 가지를 고정한다.

- 같은 카탈로그 → 같은 객체·같은 `bake_hash`(메모이즈, 결정론).
- 카탈로그 한 값(사거리·전투력·지형 보정)만 바뀌어도 `bake_hash`가 바뀐다.
- 테이블이 카탈로그 조회 결과와 **같은 값**을 준다(컴파일러 자체의 정확성).
"""

from __future__ import annotations

from typing import Any, get_args

import pytest

from commandgrid.core.bake import (
    BAKE_VERSION,
    BAND_NAMES,
    NO_BAND,
    ORDER_KINDS,
    BakedOntology,
    bake,
)
from commandgrid.core.ontology import OntologyCatalog
from commandgrid.core.orders import OrderKind
from commandgrid.core.terrain import Band
from commandgrid.scenarios import DEFAULT_CATALOG, build_beachhead_scenario

UNITS: tuple[str, ...] = tuple(unit.unit_type for unit in DEFAULT_CATALOG.unit_types)
CAPABILITIES: tuple[str, ...] = tuple(spec.capability for spec in DEFAULT_CATALOG.capabilities)


def _changed(catalog: OntologyCatalog, **update: Any) -> OntologyCatalog:
    return catalog.model_copy(update=update)


@pytest.mark.determinism
def test_bake_is_pure_and_memoised() -> None:
    """같은 카탈로그는 같은 객체를 돌려준다 — 교전 시작 1회 컴파일 계약(K-5)."""
    first = bake(DEFAULT_CATALOG)
    second = bake(DEFAULT_CATALOG)
    assert first is second
    # 내용이 같고 객체가 다른 카탈로그도 같은 지문이면 같은 테이블이다.
    copy = OntologyCatalog.model_validate_json(DEFAULT_CATALOG.canonical_json())
    assert bake(copy) is first


@pytest.mark.determinism
def test_bake_hash_is_stable_and_shaped() -> None:
    baked = bake(DEFAULT_CATALOG)
    assert baked.bake_version == BAKE_VERSION
    assert len(baked.bake_hash) == 16
    assert baked.ontology_hash == DEFAULT_CATALOG.catalog_hash()
    assert baked.bake_hash != baked.ontology_hash


@pytest.mark.determinism
def test_tables_are_the_catalog_values() -> None:
    """컴파일 결과가 카탈로그 조회와 같은 값이어야 한다(컴파일 버그 = R-17)."""
    baked = bake(DEFAULT_CATALOG)
    for kind in UNITS:
        assert baked.sensor_of(kind) == DEFAULT_CATALOG.sensor_range(kind)
        assert baked.power_of(kind) == DEFAULT_CATALOG.base_power(kind)
        assert baked.speed_of(kind) == DEFAULT_CATALOG.speed(kind)
        for capability in CAPABILITIES:
            assert baked.has(kind, capability) == DEFAULT_CATALOG.has_capability(kind, capability)
            assert baked.ammo_cost(kind, capability) == DEFAULT_CATALOG.ammo_cost_for(
                kind, capability
            )
            assert baked.damage(kind, capability) == DEFAULT_CATALOG.damage_for(kind, capability)
            for band in (*BAND_NAMES, None):
                assert baked.reach(kind, capability, band) == DEFAULT_CATALOG.range_for(
                    kind, capability, band
                )
                assert baked.effectiveness(
                    kind, capability, band
                ) == DEFAULT_CATALOG.effectiveness_for(kind, capability, band)
    assert baked.naval_range() == DEFAULT_CATALOG.naval_range()
    assert baked.naval_damage() == DEFAULT_CATALOG.naval_damage()
    assert baked.gunline_x() == DEFAULT_CATALOG.naval.gunline_x
    assert baked.msr_bonus_per_tick() == DEFAULT_CATALOG.msr_repair.bonus_per_tick
    assert baked.msr_radius() == DEFAULT_CATALOG.msr_repair.engineer_radius_sectors
    assert baked.jam_radius() == DEFAULT_CATALOG.jamming.radius_sectors
    assert baked.jam_strength() == DEFAULT_CATALOG.jamming.strength
    assert baked.order_kinds("ARTILLERY") == DEFAULT_CATALOG.order_kinds_for("ARTILLERY")


@pytest.mark.determinism
def test_terrain_column_for_no_band_is_the_base_range() -> None:
    baked = bake(DEFAULT_CATALOG)
    assert baked.band_index(None) == NO_BAND
    assert baked.reach("ARMOR", "DIRECT_FIRE", None) == 3
    # 지형 보정은 열로 들어간다 — 능선에서 공병 MSR_REPAIR 효율은 60%, 지형 없음은 100%.
    assert baked.effectiveness("ENGINEER", "MSR_REPAIR", "RIDGE") == 600
    assert baked.effectiveness("ENGINEER", "MSR_REPAIR", None) == 1000
    assert baked.effectiveness("INFANTRY", "MSR_REPAIR", None) == 0  # 능력 없음


@pytest.mark.determinism
def test_one_value_change_changes_the_bake_hash() -> None:
    """사거리·전투력·지형 보정 한 줄만 바꿔도 bake 지문이 달라진다."""
    base = bake(DEFAULT_CATALOG)

    units = tuple(
        unit.model_copy(update={"base_power": unit.base_power + 1})
        if unit.unit_type == "ARMOR"
        else unit
        for unit in DEFAULT_CATALOG.unit_types
    )
    power = bake(_changed(DEFAULT_CATALOG, unit_types=units))
    assert power.ontology_hash != base.ontology_hash
    assert power.bake_hash != base.bake_hash

    weapons = tuple(
        weapon.model_copy(update={"range_sectors": weapon.range_sectors + 1})
        if weapon.weapon_id == "WPN-TANK-GUN"
        else weapon
        for weapon in DEFAULT_CATALOG.weapons
    )
    reach = bake(_changed(DEFAULT_CATALOG, weapons=weapons))
    assert reach.bake_hash != base.bake_hash

    modifiers = tuple(
        modifier.model_copy(update={"range_milli": 900})
        if modifier.terrain == "RIDGE" and modifier.capability == "DIRECT_FIRE"
        else modifier
        for modifier in DEFAULT_CATALOG.terrain_modifiers
    )
    terrain = bake(_changed(DEFAULT_CATALOG, terrain_modifiers=modifiers))
    assert terrain.bake_hash != base.bake_hash


@pytest.mark.determinism
def test_world_binds_the_baked_tables() -> None:
    world = build_beachhead_scenario(seed=7)
    assert isinstance(world.baked, BakedOntology)
    assert world.baked is bake(world.ontology)
    assert world.ontology_hash == world.ontology.catalog_hash()
    assert world.bake_hash == world.baked.bake_hash


@pytest.mark.determinism
def test_bake_version_and_enumerations_are_pinned() -> None:
    """bake 계약의 어휘가 코드와 어긋나지 않게 고정한다(드리프트 방지)."""
    assert BAKE_VERSION == 1
    assert set(BAND_NAMES) == set(get_args(Band))
    assert list(ORDER_KINDS) == list(get_args(OrderKind))
    assert bake(DEFAULT_CATALOG).unit_kinds == UNITS
    assert bake(DEFAULT_CATALOG).capabilities == CAPABILITIES
