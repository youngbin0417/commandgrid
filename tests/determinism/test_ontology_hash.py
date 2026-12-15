"""결정론 — 카탈로그 지문이 상태 해시와 프롬프트 컨텍스트에 반영되는가.

카탈로그가 상태에 들어가므로 사거리·전투력·상성 데이터를 바꾸면 리플레이 해시가 바뀐다. 그것이
의도된 계약이다: 데이터 변경이 조용히 지나가지 않는다. 동시에 **동적 suffix**는 카탈로그를 싣지
않아야 프롬프트 캐시가 유지된다.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from commandgrid.core.snapshot import build_snapshot
from commandgrid.scenarios import DEFAULT_CATALOG, build_beachhead_scenario


def _with_power(world: Any, delta: int) -> Any:
    catalog = world.ontology
    units = tuple(
        unit.model_copy(update={"base_power": unit.base_power + delta})
        if unit.unit_type == "ARMOR"
        else unit
        for unit in catalog.unit_types
    )
    return world.model_copy(update={"ontology": catalog.model_copy(update={"unit_types": units})})


@pytest.mark.determinism
def test_catalog_hash_is_part_of_the_state_hash() -> None:
    world = build_beachhead_scenario(seed=7)
    changed = _with_power(world, 1)
    assert world.catalog_hash != changed.catalog_hash
    assert world.state_hash() != changed.state_hash()
    # 같은 카탈로그·같은 상태면 해시가 같다(결정론).
    assert world.state_hash() == build_beachhead_scenario(seed=7).state_hash()


@pytest.mark.determinism
def test_static_context_id_tracks_the_catalog() -> None:
    world = build_beachhead_scenario(seed=7)
    changed = _with_power(world, 1)
    assert world.static_context_id() != changed.static_context_id()
    # 진영이 달라도 정적 컨텍스트는 같다(캐시 키는 진영·역할을 따로 붙인다).
    assert (
        build_snapshot(world, "BLUE", "COMMANDER").static_context_id
        == build_snapshot(world, "RED", "COMMANDER").static_context_id
    )


@pytest.mark.determinism
def test_dynamic_payload_carries_no_ontology() -> None:
    world = build_beachhead_scenario(seed=7)
    snapshot = build_snapshot(world, "BLUE", "BATTALION", formation_id="BLU-FMN-01")
    payload = snapshot.payload()
    assert "cg-ontology" not in payload
    assert "ontology" not in payload
    assert (
        snapshot.digest()
        == build_snapshot(world, "BLUE", "BATTALION", formation_id="BLU-FMN-01").digest()
    )
    # 카탈로그가 바뀌면 동적 suffix에서 바뀌는 것은 `static_context_id` 하나뿐이다 — 카탈로그
    # 본문은 suffix에 없다(본문이 들어가면 관측마다 토큰이 늘고 캐시가 깨진다).
    changed = _with_power(world, 1)
    same_payload = json.loads(
        build_snapshot(changed, "BLUE", "BATTALION", formation_id="BLU-FMN-01").payload()
    )
    original_payload = json.loads(payload)
    assert same_payload.pop("static_context_id") != original_payload.pop("static_context_id")
    assert same_payload == original_payload
    # 스냅샷은 어댑터에게 카탈로그를 전달한다(prefix 조립용, 직렬화 제외).
    assert snapshot.ontology is not None
    assert snapshot.ontology.catalog_hash() == DEFAULT_CATALOG.catalog_hash()
