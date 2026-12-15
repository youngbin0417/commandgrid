"""온톨로지 카탈로그 무결성 — 데이터·해시·능력 조회·프롬프트 요약.

여기서 고정하는 것:

- 카탈로그는 **모든 병종**을 정의하고, 참조(무기·능력)가 끊기지 않는다.
- 사거리·전투력·기동·관측 수치가 이전 하드코딩 상수와 **정확히 같다**(밸런스 회귀 방지).
- 지문(`catalog_hash`)은 정렬·직렬화에 안정적이고, 값이 바뀌면 바뀐다.
- 지형 보정은 장식이 아니다 — 데이터를 바꾸면 유효 사거리가 실제로 바뀐다.
"""

from __future__ import annotations

import json
from typing import get_args

import pytest
from pydantic import ValidationError

from commandgrid.core.bake import bake
from commandgrid.core.ids import sector
from commandgrid.core.ontology import (
    NAVAL_WEAPON_ID,
    UNIT_KINDS,
    Capability,
    OntologyCatalog,
    UnitKind,
)
from commandgrid.core.orders import ORDER_ADAPTER, OrderKind
from commandgrid.core.units import naval_in_range
from commandgrid.scenarios import DEFAULT_CATALOG, load_catalog, load_catalog_text

#: PR #6 이전 `core/units.py`의 하드코딩 표. 카탈로그는 이 값과 **같아야** 한다 —
#: 다르면 밸런스가 조용히 바뀐 것이다(§6.4, N-17).
LEGACY_POWER = {
    "INFANTRY": 700,
    "ARMOR": 1000,
    "ARTILLERY": 350,
    "RECON": 400,
    "SAM": 250,
    "ENGINEER": 300,
    "SUPPLY": 100,
    "EW": 150,
    "MARINE": 650,
}
LEGACY_SPEED = {
    "INFANTRY": 500,
    "ARMOR": 1250,
    "ARTILLERY": 400,
    "RECON": 1500,
    "SAM": 700,
    "ENGINEER": 400,
    "SUPPLY": 900,
    "EW": 700,
    "MARINE": 600,
}
LEGACY_SENSOR = {
    "INFANTRY": 2,
    "ARMOR": 2,
    "ARTILLERY": 1,
    "RECON": 4,
    "SAM": 4,
    "ENGINEER": 1,
    "SUPPLY": 1,
    "EW": 3,
    "MARINE": 2,
}
LEGACY_DIRECT = {
    "INFANTRY": 2,
    "ARMOR": 3,
    "ARTILLERY": 0,
    "RECON": 2,
    "SAM": 1,
    "ENGINEER": 1,
    "SUPPLY": 0,
    "EW": 0,
    "MARINE": 2,
}


def test_catalog_defines_every_unit_kind() -> None:
    catalog = DEFAULT_CATALOG
    assert set(UNIT_KINDS) == set(get_args(UnitKind))
    assert {unit.unit_type for unit in catalog.unit_types} == set(UNIT_KINDS)


def test_catalog_numbers_match_legacy_constants() -> None:
    catalog = DEFAULT_CATALOG
    for kind, power in LEGACY_POWER.items():
        assert catalog.base_power(kind) == power, kind  # type: ignore[arg-type]
    for kind, speed in LEGACY_SPEED.items():
        assert catalog.speed(kind) == speed, kind  # type: ignore[arg-type]
    for kind, sensor in LEGACY_SENSOR.items():
        assert catalog.sensor_range(kind) == sensor, kind  # type: ignore[arg-type]
    for kind, reach in LEGACY_DIRECT.items():
        assert catalog.range_for(kind, "DIRECT_FIRE") == reach, kind  # type: ignore[arg-type]


def test_catalog_keeps_fire_and_jam_ranges() -> None:
    catalog = DEFAULT_CATALOG
    assert catalog.range_for("ARTILLERY", "INDIRECT_FIRE") == 8
    assert catalog.range_for("EW", "JAMMING") == 6
    assert catalog.naval_range() == 8
    assert catalog.naval.gunline_x == 1
    assert catalog.jamming.radius_sectors == 3
    assert catalog.jamming.strength == 700
    assert catalog.msr_repair.bonus_per_tick == 20
    # 능력이 없는 병종은 사거리 0 — '할 수 없다'와 같은 뜻이다.
    assert catalog.range_for("INFANTRY", "INDIRECT_FIRE") == 0
    assert catalog.range_for("ARTILLERY", "DIRECT_FIRE") == 0
    assert catalog.range_for("ARMOR", "JAMMING") == 0


def test_naval_range_uses_catalog_gunline() -> None:
    catalog = DEFAULT_CATALOG
    assert naval_in_range(sector(9, 9), bake(catalog))
    assert not naval_in_range(sector(10, 9), bake(catalog))
    # 출발선을 옮기면 판정이 따라 움직인다 — 상수가 아니라 데이터다.
    shifted = catalog.model_copy(
        update={"naval": catalog.naval.model_copy(update={"gunline_x": 3})}
    )
    assert naval_in_range(sector(11, 9), bake(shifted))  # 3 + 8 = 11 → 딱 사거리
    assert not naval_in_range(sector(12, 9), bake(shifted))


def test_catalog_hash_is_stable_and_pinned() -> None:
    catalog = DEFAULT_CATALOG
    assert catalog.catalog_hash() == load_catalog().catalog_hash()
    # 데이터 파일을 의도적으로 고쳤다면 이 값을 갱신하고 PR 본문에 이유를 적는다.
    assert catalog.catalog_hash() == "b467bace83dcba9d75078bf64b237724"
    assert catalog.canonical_json() == json.dumps(
        json.loads(catalog.canonical_json()), sort_keys=True, separators=(",", ":")
    )


def test_catalog_hash_changes_with_a_value() -> None:
    catalog = DEFAULT_CATALOG
    units = tuple(
        unit.model_copy(update={"base_power": unit.base_power + 1})
        if unit.unit_type == "ARMOR"
        else unit
        for unit in catalog.unit_types
    )
    changed = catalog.model_copy(update={"unit_types": units})
    assert changed.catalog_hash() != catalog.catalog_hash()


def test_catalog_is_order_insensitive() -> None:
    """같은 데이터를 다른 순서로 적어도 같은 카탈로그다 — 해시가 저자 순서에 흔들리지 않는다."""
    catalog = DEFAULT_CATALOG
    doc = _document()
    for key in ("unit_types", "weapons", "capabilities", "terrain_modifiers"):
        values = doc[key]
        assert isinstance(values, list)
        doc[key] = list(reversed(values))
    shuffled = OntologyCatalog.model_validate(doc)
    assert shuffled.catalog_hash() == catalog.catalog_hash()


def test_relations_cover_equips_targets_capabilities_and_permits() -> None:
    catalog = DEFAULT_CATALOG
    rows = {(row.subject, row.predicate, row.object) for row in catalog.relations()}
    assert ("ARTILLERY", "EQUIPS", "WPN-HOWITZER") in rows
    assert ("ARTILLERY", "HAS_CAPABILITY", "INDIRECT_FIRE") in rows
    assert ("WPN-HOWITZER", "TARGETS", "LAND") in rows
    assert ("WPN-SAM-MISSILE", "TARGETS", "AIR") in rows
    assert ("WPN-SAM-MISSILE", "COUNTERS", "RECON_RELAY") in rows
    assert ("INDIRECT_FIRE", "PERMITS", "support_fire") in rows
    assert ("MSR_REPAIR", "PERMITS", "support_fire") not in rows
    # 정렬된 튜플이라 같은 카탈로그면 같은 순서다.
    assert list(catalog.relations()) == sorted(
        catalog.relations(), key=lambda row: (row.subject, row.predicate, row.object)
    )


def test_declared_order_kinds_are_real_orders() -> None:
    known = set(get_args(OrderKind))
    for spec in DEFAULT_CATALOG.capabilities:
        assert set(spec.order_kinds) <= known, spec.capability
    # 능력 → 명령 매핑이 실제 명령 스키마와 연결되어 있다.
    assert set(DEFAULT_CATALOG.order_kinds_for("ARTILLERY")) == {"support_fire"}
    assert set(DEFAULT_CATALOG.order_kinds_for("EW")) == {"jam"}
    assert "support_fire" not in DEFAULT_CATALOG.order_kinds_for("INFANTRY")
    assert ORDER_ADAPTER is not None


def test_terrain_modifier_changes_effective_range() -> None:
    catalog = DEFAULT_CATALOG
    modifiers = tuple(
        modifier.model_copy(update={"range_milli": 500})
        if (modifier.terrain, modifier.capability) == ("RIDGE", "DIRECT_FIRE")
        else modifier
        for modifier in catalog.terrain_modifiers
    )
    half = catalog.model_copy(update={"terrain_modifiers": modifiers})
    assert half.range_for("ARMOR", "DIRECT_FIRE", "RIDGE") == 1  # 3 * 500/1000
    assert half.range_for("ARMOR", "DIRECT_FIRE", "VALLEY_ROAD") == 3
    # 기준 카탈로그는 지형 보정이 중립이다(기존 수치 유지).
    assert catalog.range_for("ARMOR", "DIRECT_FIRE", "RIDGE") == 3


def test_msr_repair_effectiveness_is_lower_on_ridge() -> None:
    catalog = DEFAULT_CATALOG
    assert catalog.effectiveness_for("ENGINEER", "MSR_REPAIR", "VALLEY_ROAD") == 1000
    assert catalog.effectiveness_for("ENGINEER", "MSR_REPAIR", "RIDGE") == 600
    assert catalog.effectiveness_for("INFANTRY", "MSR_REPAIR", "VALLEY_ROAD") == 0


def test_brief_summarises_abilities_without_braces_or_enemy_text() -> None:
    brief = DEFAULT_CATALOG.brief()
    assert "CATALOG cg-ontology" in brief
    assert "ARTILLERY: indirect 8" in brief
    assert "JAMMING(6)" in brief
    assert "MSR_REPAIR" in brief
    assert "RED-" not in brief and "BLUE-" not in brief
    assert brief == DEFAULT_CATALOG.brief()  # 순수 함수
    # 프롬프트 조립(`str.format`)이 깨지지 않도록 중괄호가 없다.
    assert "{" not in brief and "}" not in brief


def test_catalog_document_on_disk_is_the_default_catalog() -> None:
    from importlib.resources import files

    text = files("commandgrid").joinpath("data", "ontology.json").read_text(encoding="utf-8")
    assert load_catalog_text(text).catalog_hash() == DEFAULT_CATALOG.catalog_hash()


def _document() -> dict[str, object]:
    return json.loads(DEFAULT_CATALOG.canonical_json())


def test_catalog_rejects_unknown_weapon_reference() -> None:
    doc = _document()
    units = doc["unit_types"]
    assert isinstance(units, list)
    units[0]["weapons"] = ["WPN-NOT-A-WEAPON"]
    with pytest.raises(ValidationError, match="unknown weapon"):
        OntologyCatalog.model_validate(doc)


def test_catalog_rejects_equipping_without_the_capability() -> None:
    doc = _document()
    units = doc["unit_types"]
    assert isinstance(units, list)
    for unit in units:
        if unit["unit_type"] == "ARTILLERY":
            unit["capabilities"] = ["SPOTTER"]
    with pytest.raises(ValidationError, match="lacks INDIRECT_FIRE"):
        OntologyCatalog.model_validate(doc)


def test_catalog_rejects_missing_unit_type_and_duplicates() -> None:
    doc = _document()
    units = doc["unit_types"]
    assert isinstance(units, list)
    doc["unit_types"] = [unit for unit in units if unit["unit_type"] != "MARINE"]
    with pytest.raises(ValidationError, match="not defined"):
        OntologyCatalog.model_validate(doc)

    doc = _document()
    units = doc["unit_types"]
    assert isinstance(units, list)
    doc["unit_types"] = [*units, units[0]]
    with pytest.raises(ValidationError, match="duplicate unit_type"):
        OntologyCatalog.model_validate(doc)


def test_catalog_requires_the_naval_weapon() -> None:
    doc = _document()
    weapons = doc["weapons"]
    assert isinstance(weapons, list)
    doc["weapons"] = [w for w in weapons if w["weapon_id"] != NAVAL_WEAPON_ID]
    with pytest.raises(ValidationError, match="missing WPN-NAVAL-GUN"):
        OntologyCatalog.model_validate(doc)


def test_every_capability_is_used_by_some_unit() -> None:
    catalog = DEFAULT_CATALOG
    used: set[Capability] = {
        capability
        for unit in catalog.unit_types
        for capability in get_args(Capability)
        if unit.has(capability)
    }
    declared = {spec.capability for spec in catalog.capabilities}
    assert declared - used == set()
