"""베이크 온톨로지 — 카탈로그를 교전 시작에 **한 번** 컴파일한 정수 테이블 (I-11, R-17).

이 모듈이 지키는 것

- **핫패스 온톨로지 0**: `step()`·`validate_order()`·관측 판정은 `OntologyCatalog`의 조회 메서드를
  부르지 않는다. 교전 시작에 `bake(catalog)`가 만든 정수 테이블만 O(1)로 읽는다. 계약의 강제는
  리뷰가 아니라 **bake 가드 테스트**다 — 카탈로그 조회 메서드를 전부 예외로 바꾼 채 1,000틱을
  완주해야 통과한다(`tests/determinism/test_bake_guard.py`).
- **순수 함수**: `bake()`는 카탈로그의 순수 함수다. 같은 카탈로그면 같은 테이블·같은 `bake_hash`가
  나오고, 카탈로그의 한 값만 바뀌어도 `bake_hash`가 바뀐다. 그래서 리플레이는 "데이터가 다르다"
  (`ontology_hash`)와 "bake 코드가 다르다"(`bake_hash`)를 구분해 말할 수 있다(§6.3).
- **정렬 고정**(N-8): 인덱스는 카탈로그가 정규화한 순서(병종·능력 이름 정렬)를 그대로 쓴다. dict
  삽입 순서에 의존하지 않는다.
- **직렬화 제외**: 인덱스는 교전 중 상태가 아니다. `WorldState`·`OrderContext`는 `_baked`(비공개
  속성)로 들고 다니고, 해시에는 지문(`ontology_hash`·`bake_hash`)만 들어간다.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Final

from .ontology import Capability, OntologyCatalog, UnitKind
from .terrain import Band

#: bake 계약 버전. 정수 테이블의 **의미**가 바뀌면 올린다(해시가 바뀌고 리플레이 사유가 갈린다).
BAKE_VERSION: Final[int] = 1

#: 지형대의 정수 열 순서. 지형이 없는 판정(최소 컨텍스트)은 마지막 열(`NO_BAND`)을 쓴다.
BAND_NAMES: Final[tuple[Band, ...]] = ("COASTAL", "VALLEY_ROAD", "RIDGE")
NO_BAND: Final[int] = len(BAND_NAMES)
#: 지형대 열 수 — 3개 지형 + "지형 없음" 1개.
BAND_COLUMNS: Final[int] = NO_BAND + 1

#: 명령 종류의 정수 비트 순서. `core.orders.OrderKind`와 어긋나면 테스트가 잡는다.
ORDER_KINDS: Final[tuple[str, ...]] = (
    "move",
    "attack",
    "defend",
    "support_fire",
    "resupply",
    "recon",
    "jam",
    "withdraw",
    "hold",
    "sortie",
    "naval_gunfire",
)


class BakeViolation(RuntimeError):
    """핫패스가 카탈로그를 조회했거나 bake를 다시 돌리려 했다 (I-11·R-17 위반)."""


def _digest(payload: object) -> str:
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.blake2b(blob.encode(), digest_size=8).hexdigest()


@dataclass(frozen=True)
class BakedOntology:
    """카탈로그를 컴파일한 고정 정수 테이블. 조회는 전부 리스트 인덱싱이다.

    `range_flat`·`effectiveness_flat`은 `[unit][capability][band]`를 평탄화한 것이고,
    `ammo_cost_flat`·`damage_flat`은 지형과 무관하므로 `[unit][capability]`다. 인덱스는
    `unit_of`·`capability_of`·`band_of`의 정수 값이다.
    """

    ontology_hash: str
    bake_hash: str
    bake_version: int
    unit_kinds: tuple[str, ...]
    capabilities: tuple[str, ...]
    bands: tuple[str, ...]
    unit_of: Mapping[str, int] = field(repr=False)
    capability_of: Mapping[str, int] = field(repr=False)
    band_of: Mapping[str, int] = field(repr=False)
    sensor_range: tuple[int, ...]
    base_power: tuple[int, ...]
    speed_milli: tuple[int, ...]
    capability_mask: tuple[int, ...]
    order_kind_mask: tuple[int, ...]
    range_flat: tuple[int, ...] = field(repr=False)
    effectiveness_flat: tuple[int, ...] = field(repr=False)
    ammo_cost_flat: tuple[int, ...] = field(repr=False)
    damage_flat: tuple[int, ...] = field(repr=False)
    naval: tuple[int, int, int]
    msr_repair: tuple[int, int]
    jamming: tuple[int, int]

    # --- 인덱스 --------------------------------------------------------------

    def index_of(self, kind: str) -> int:
        try:
            return self.unit_of[kind]
        except KeyError as exc:  # 카탈로그가 정의하지 않은 병종 — 판정 전에 걸러야 한다
            raise KeyError(f"unit kind not baked: {kind}") from exc

    def capability_index(self, capability: str) -> int:
        return self.capability_of[capability]

    def band_index(self, band: str | None) -> int:
        """지형대 열. `None`이면 "지형 없음" 열이다(보정 1000)."""
        if band is None:
            return NO_BAND
        return self.band_of.get(band, NO_BAND)

    # --- O(1) 조회 -----------------------------------------------------------

    def reach(self, kind: str, capability: str, band: str | None = None) -> int:
        """유효 사거리(sector). 능력이 없으면 0 — "할 수 없다"와 같은 뜻이다."""
        flat = self.range_flat
        column = (
            self.index_of(kind) * len(self.capabilities) + self.capability_index(capability)
        ) * (BAND_COLUMNS)
        return flat[column + self.band_index(band)]

    def effectiveness(self, kind: str, capability: str, band: str | None = None) -> int:
        flat = self.effectiveness_flat
        column = (
            self.index_of(kind) * len(self.capabilities) + self.capability_index(capability)
        ) * (BAND_COLUMNS)
        return flat[column + self.band_index(band)]

    def ammo_cost(self, kind: str, capability: str) -> int:
        return self.ammo_cost_flat[
            self.index_of(kind) * len(self.capabilities) + self.capability_index(capability)
        ]

    def damage(self, kind: str, capability: str) -> int:
        return self.damage_flat[
            self.index_of(kind) * len(self.capabilities) + self.capability_index(capability)
        ]

    def has(self, kind: str, capability: str) -> bool:
        """병종이 그 능력을 갖는가 — 비트 마스크 한 번."""
        bit = 1 << self.capability_index(capability)
        return bool(self.capability_mask[self.index_of(kind)] & bit)

    def sensor_of(self, kind: str) -> int:
        return self.sensor_range[self.index_of(kind)]

    def power_of(self, kind: str) -> int:
        return self.base_power[self.index_of(kind)]

    def speed_of(self, kind: str) -> int:
        return self.speed_milli[self.index_of(kind)]

    def order_kinds(self, kind: str) -> tuple[str, ...]:
        """그 병종이 능력으로 허용되는 명령 종류(정렬). 프롬프트·좌석 스펙이 읽는다."""
        mask = self.order_kind_mask[self.index_of(kind)]
        return tuple(name for bit, name in enumerate(ORDER_KINDS) if mask & (1 << bit))

    def naval_range(self) -> int:
        return self.naval[1]

    def naval_damage(self) -> int:
        return self.naval[2]

    def gunline_x(self) -> int:
        return self.naval[0]

    def msr_bonus_per_tick(self) -> int:
        return self.msr_repair[0]

    def msr_radius(self) -> int:
        return self.msr_repair[1]

    def jam_radius(self) -> int:
        return self.jamming[0]

    def jam_strength(self) -> int:
        return self.jamming[1]

    def fingerprint(self) -> dict[str, object]:
        """bake 지문의 입력. 정수 테이블 전체 + 계약 버전 + 카탈로그 지문."""
        return {
            "bake_version": self.bake_version,
            "ontology_hash": self.ontology_hash,
            "unit_kinds": list(self.unit_kinds),
            "capabilities": list(self.capabilities),
            "bands": list(self.bands),
            "sensor_range": list(self.sensor_range),
            "base_power": list(self.base_power),
            "speed_milli": list(self.speed_milli),
            "capability_mask": list(self.capability_mask),
            "order_kind_mask": list(self.order_kind_mask),
            "range_flat": list(self.range_flat),
            "effectiveness_flat": list(self.effectiveness_flat),
            "ammo_cost_flat": list(self.ammo_cost_flat),
            "damage_flat": list(self.damage_flat),
            "naval": list(self.naval),
            "msr_repair": list(self.msr_repair),
            "jamming": list(self.jamming),
        }


def _compile(catalog: OntologyCatalog, ontology_hash: str) -> BakedOntology:
    """카탈로그 → 정수 테이블. **여기서만** 카탈로그 조회 메서드를 부른다."""
    kinds: tuple[UnitKind, ...] = tuple(unit.unit_type for unit in catalog.unit_types)
    capabilities: tuple[Capability, ...] = tuple(spec.capability for spec in catalog.capabilities)
    unit_index: dict[str, int] = {kind: index for index, kind in enumerate(kinds)}
    capability_index: dict[str, int] = {
        capability: index for index, capability in enumerate(capabilities)
    }
    band_index: dict[str, int] = {name: index for index, name in enumerate(BAND_NAMES)}
    unit_of = MappingProxyType(unit_index)
    capability_of = MappingProxyType(capability_index)
    band_of = MappingProxyType(band_index)

    sensor_range: list[int] = []
    base_power: list[int] = []
    speed_milli: list[int] = []
    capability_mask: list[int] = []
    order_kind_mask: list[int] = []
    range_flat: list[int] = []
    effectiveness_flat: list[int] = []
    ammo_cost_flat: list[int] = []
    damage_flat: list[int] = []
    bands: tuple[Band | None, ...] = (*BAND_NAMES, None)

    for kind in kinds:
        sensor_range.append(catalog.sensor_range(kind))
        base_power.append(catalog.base_power(kind))
        speed_milli.append(catalog.speed(kind))
        mask = 0
        for capability in capabilities:
            if catalog.has_capability(kind, capability):
                mask |= 1 << capability_of[capability]
        capability_mask.append(mask)
        orders = 0
        for name in catalog.order_kinds_for(kind):
            if name in ORDER_KINDS:
                orders |= 1 << ORDER_KINDS.index(name)
        order_kind_mask.append(orders)
        for capability in capabilities:
            for band in bands:
                range_flat.append(catalog.range_for(kind, capability, band))
                effectiveness_flat.append(catalog.effectiveness_for(kind, capability, band))
            ammo_cost_flat.append(catalog.ammo_cost_for(kind, capability))
            damage_flat.append(catalog.damage_for(kind, capability))

    naval = (catalog.naval.gunline_x, catalog.naval_range(), catalog.naval_damage())
    msr_repair = (catalog.msr_repair.bonus_per_tick, catalog.msr_repair.engineer_radius_sectors)
    jamming = (catalog.jamming.radius_sectors, catalog.jamming.strength)

    tables = BakedOntology(
        ontology_hash=ontology_hash,
        bake_hash="",
        bake_version=BAKE_VERSION,
        unit_kinds=tuple(kinds),
        capabilities=tuple(capabilities),
        bands=BAND_NAMES,
        unit_of=unit_of,
        capability_of=capability_of,
        band_of=band_of,
        sensor_range=tuple(sensor_range),
        base_power=tuple(base_power),
        speed_milli=tuple(speed_milli),
        capability_mask=tuple(capability_mask),
        order_kind_mask=tuple(order_kind_mask),
        range_flat=tuple(range_flat),
        effectiveness_flat=tuple(effectiveness_flat),
        ammo_cost_flat=tuple(ammo_cost_flat),
        damage_flat=tuple(damage_flat),
        naval=naval,
        msr_repair=msr_repair,
        jamming=jamming,
    )
    return replace(tables, bake_hash=_digest(tables.fingerprint()))


#: 메모이즈 — `ontology_hash` 키, append-only. 같은 카탈로그를 두 번 컴파일하지 않는다.
_MEMO: dict[str, BakedOntology] = {}


def bake(catalog: OntologyCatalog) -> BakedOntology:
    """카탈로그를 정수 테이블로 컴파일한다(순수 + 메모이즈).

    교전 시작·시나리오 로드에서 한 번 부르고, 그 뒤로는 `WorldState.baked`를 그대로 넘긴다.
    """
    ontology_hash = catalog.catalog_hash()
    cached = _MEMO.get(ontology_hash)
    if cached is not None:
        return cached
    built = _compile(catalog, ontology_hash)
    _MEMO.setdefault(ontology_hash, built)
    return _MEMO[ontology_hash]


def bake_of_hash(ontology_hash: str) -> BakedOntology | None:
    """이미 컴파일한 카탈로그 지문의 테이블. 없으면 `None`(새로 bake하지 않는다)."""
    return _MEMO.get(ontology_hash)
