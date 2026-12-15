"""해시 계약 v2 — 상태 해시가 온톨로지 지문을 포함하고, 카탈로그 본문은 다시 싣지 않는다.

계약(H-1~H-3):

- `state_hash()`는 **항상** `ontology_hash`·`bake_hash`·`hash_contract_version`을 입력에 넣는다.
- 카탈로그 본문(약 8 KB)은 해시 입력에서 빠진다 — 매 해시마다 재직렬화하지 않는다.
- 값이 다른 아티팩트와 섞이면 검증기가 **다른 사유로** 거부한다(리플레이 1순위 검사).
"""

from __future__ import annotations

import hashlib
import json

import pytest

from commandgrid.core.world import HASH_CONTRACT_VERSION
from commandgrid.scenarios import build_beachhead_scenario


def _world(seed: int = 7):
    return build_beachhead_scenario(seed=seed)


@pytest.mark.determinism
def test_hash_contract_version_is_two() -> None:
    assert HASH_CONTRACT_VERSION == 2


@pytest.mark.determinism
def test_hash_payload_carries_the_fingerprints() -> None:
    world = _world()
    payload = world.hash_payload()
    assert payload["hash_contract_version"] == 2
    assert payload["ontology_hash"] == world.ontology.catalog_hash()
    assert payload["bake_hash"] == world.baked.bake_hash
    # 카탈로그 본문은 해시 입력에 없다 — 지문이 128비트로 요약한다.
    assert "ontology" not in payload
    assert "baked" not in payload


@pytest.mark.determinism
def test_hash_payload_is_smaller_than_the_state_dump() -> None:
    """카탈로그 본문을 빼면 해시 입력이 줄어든다(설계 §1.5: 72,804 B 중 8,092 B)."""
    world = _world()
    full = json.dumps(world.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    hashed = world.canonical_json()
    catalog = len(world.ontology.canonical_json())
    assert len(hashed) < len(full)
    assert len(full) - len(hashed) >= catalog // 2
    # 해시 자체는 여전히 12바이트(=24자) blake2b다.
    assert len(world.state_hash()) == 24


@pytest.mark.determinism
def test_hash_matches_the_hand_computed_contract() -> None:
    """계약을 그대로 손으로 계산해도 같은 해시 — 구현이 문서와 같은 정의인지 본다(§6.1)."""
    world = _world()
    payload = world.model_dump(mode="json", exclude={"ontology"})
    payload["ontology_hash"] = world.ontology_hash
    payload["bake_hash"] = world.bake_hash
    payload["hash_contract_version"] = 2
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    assert hashlib.blake2b(blob.encode(), digest_size=12).hexdigest() == world.state_hash()


@pytest.mark.determinism
def test_ontology_change_moves_the_hash_through_the_fingerprint() -> None:
    world = _world()
    changed_catalog = world.ontology.model_copy(
        update={
            "unit_types": tuple(
                unit.model_copy(update={"base_power": unit.base_power + 1})
                if unit.unit_type == "ARMOR"
                else unit
                for unit in world.ontology.unit_types
            )
        }
    )
    changed = world.model_copy(update={"ontology": changed_catalog})
    assert changed.baked is not world.baked  # 카탈로그가 바뀌면 테이블도 다시 컴파일한다(R-17)
    assert changed.ontology_hash != world.ontology_hash
    assert changed.bake_hash != world.bake_hash
    assert changed.state_hash() != world.state_hash()


@pytest.mark.determinism
def test_catalog_hash_is_a_deprecated_alias_of_ontology_hash() -> None:
    world = _world()
    assert world.catalog_hash == world.ontology_hash
