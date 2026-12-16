"""온톨로지 카탈로그 — 병종·무기·능력·상성·제약을 **데이터**로 정의하는 계약 계층.

이 모듈이 지키는 것

- **순수성**(N-4/N-5): `core/`는 파일을 읽지 않는다. 카탈로그 문서를 읽는 일은
  `scenarios/ontology.py`가 하고, 여기에는 값과 **순수 조회 함수**만 있다. `WorldState`는
  불변 `OntologyCatalog`를 들고 다니며 엔진은 `world.ontology`로만 수치를 얻는다.
- **결정론**(N-9): `catalog_hash()`가 카탈로그 전체의 지문이다. `WorldState`가 이것을 포함하므로
  사거리·전투력·상성 데이터가 바뀌면 리플레이 해시가 바뀐다 — 데이터 변경이 조용히 지나가지 않는다.
- **단일 출처**: 사거리·전투력·기동·관측·재밍 반경·함포 사거리는 코드 상수가 아니라 카탈로그에
  있다. 조회는 정렬된 튜플 위에서만 하므로 dict 삽입 순서에 의존하지 않는다(N-8).

관계(링크)는 스펙에서 **파생**한다(`relations()`): `UnitType -EQUIPS-> WeaponSystem`,
`WeaponSystem -TARGETS-> Domain`, `UnitType -HAS_CAPABILITY-> Capability`,
`WeaponSystem -COUNTERS-> Capability`, `Capability -PERMITS-> OrderKind`. 한 곳(스펙)만 고치면
관계 그래프·프롬프트 요약·엔진 판정이 같이 움직인다.
"""

from __future__ import annotations

import hashlib
import json
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .terrain import Band

#: 병종. `UnitKind`는 이제 카탈로그가 정의한다 — 목록이 데이터와 어긋나면 검증이 깨진다.
UnitKind = Literal[
    "INFANTRY",
    "ARMOR",
    "ARTILLERY",
    "RECON",
    "SAM",
    "ENGINEER",
    "SUPPLY",
    "EW",
    "MARINE",
]
#: 능력이 작용하는 영역. 표적 분류(`WeaponSpec.targets`)와 능력 분류가 같은 어휘를 쓴다.
Domain = Literal["LAND", "AIR", "COMMS", "SUPPLY"]
#: 온톨로지가 정의하는 능력. 명령 판정이 병종 이름이 아니라 이 능력으로 이루어진다.
Capability = Literal[
    "DIRECT_FIRE",
    "INDIRECT_FIRE",
    "AIR_DEFENSE",
    "JAMMING",
    "RECON_RELAY",
    "RECONNAISSANCE",
    "MSR_REPAIR",
    "SPOTTER",
    "RESUPPLY",
]
WeaponKind = Literal["SMALL_ARMS", "TANK_GUN", "HOWITZER", "SAM_MISSILE", "JAMMER", "NAVAL_GUN"]
RelationPredicate = Literal[
    "EQUIPS",
    "TARGETS",
    "HAS_CAPABILITY",
    "COUNTERS",
    "PERMITS",
]

#: 카탈로그가 반드시 정의해야 하는 병종. `Literal`과의 드리프트는 테스트가 잡는다.
UNIT_KINDS: Final[tuple[UnitKind, ...]] = (
    "INFANTRY",
    "ARMOR",
    "ARTILLERY",
    "RECON",
    "SAM",
    "ENGINEER",
    "SUPPLY",
    "EW",
    "MARINE",
)
#: 함포는 오프맵 함대의 화력이라 어떤 부대도 장비하지 않는다(§2.6). 카탈로그가 이 무기를
#: 직접 가리켜 사거리·피해를 읽는다.
NAVAL_WEAPON_ID: Final[str] = "WPN-NAVAL-GUN"


class CapabilitySpec(BaseModel):
    """능력 하나의 정의 — 어느 영역에 작용하고, 어떤 명령을 허용하는가."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    capability: Capability
    domain: Domain
    order_kinds: tuple[str, ...] = ()
    description: str = Field(default="", max_length=200)


class WeaponSpec(BaseModel):
    """무기 체계. `capability`를 부여하고, 사거리·탄약 소모·피해·상성을 정한다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    weapon_id: str = Field(pattern=r"^WPN-[A-Z0-9-]{2,24}$")
    name: str = Field(default="", max_length=40)
    weapon_kind: WeaponKind
    capability: Capability
    targets: tuple[Domain, ...]
    range_sectors: int = Field(ge=0, le=40)
    min_range_sectors: int = Field(default=0, ge=0, le=40)
    ammo_cost: int = Field(default=0, ge=0, le=1000)
    damage: int = Field(default=0, ge=0, le=10_000)
    counters: tuple[Capability, ...] = ()

    @model_validator(mode="after")
    def _check_range(self) -> WeaponSpec:
        if not self.targets:
            raise ValueError(f"{self.weapon_id}: targets must not be empty")
        if self.min_range_sectors > self.range_sectors:
            raise ValueError(f"{self.weapon_id}: min_range must not exceed range")
        return self


class UnitTypeSpec(BaseModel):
    """병종 하나의 스펙 — 전투력·기동·관측·장비·능력·제약."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    unit_type: UnitKind
    name: str = Field(default="", max_length=40)
    domain: Domain = "LAND"
    base_power: int = Field(ge=0, le=10_000)
    speed_per_100_ticks_milli: int = Field(ge=0, le=10_000)
    sensor_range_sectors: int = Field(ge=0, le=20)
    weapons: tuple[str, ...] = ()
    capabilities: tuple[Capability, ...] = ()
    constraints: tuple[str, ...] = ()

    def has(self, capability: Capability) -> bool:
        return capability in self.capabilities


class TerrainModifier(BaseModel):
    """지형대와 능력의 교차 보정. 1000 = 그대로, 600 = 60%."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    terrain: Band
    capability: Capability
    range_milli: int = Field(default=1000, ge=0, le=3000)
    effectiveness_milli: int = Field(default=1000, ge=0, le=2000)


class JammingSpec(BaseModel):
    """재밍 기계장치 — 반경은 '얼마나 퍼지나', 사거리는 `WPN-JAMMER`가 정한다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    radius_sectors: int = Field(default=3, ge=0, le=10)
    strength: int = Field(default=700, ge=0, le=1000)


class NavalSpec(BaseModel):
    """오프맵 함포 — 사격 가능한 해안선 위치."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    gunline_x: int = Field(default=1, ge=0, le=31)


class RepairSpec(BaseModel):
    """MSR 복구 능력의 세기 — 공병이 보급로 근처에 있을 때의 복구 가속."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bonus_per_tick: int = Field(default=20, ge=0, le=1000)
    engineer_radius_sectors: int = Field(default=2, ge=0, le=10)


class OntologyRelation(BaseModel):
    """스펙에서 파생한 관계 한 줄. 프롬프트 요약·검사·리포트가 같은 그래프를 읽는다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    subject: str = Field(min_length=1, max_length=40)
    predicate: RelationPredicate
    object: str = Field(min_length=1, max_length=40)


class OntologyCatalog(BaseModel):
    """한 매치의 온톨로지 카탈로그. `WorldState.ontology`로 고정되어 해시에 포함된다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    catalog_id: str = Field(pattern=r"^cg-ontology-[a-z0-9-]{3,32}$")
    version: Literal[1] = 1
    capabilities: tuple[CapabilitySpec, ...]
    weapons: tuple[WeaponSpec, ...]
    unit_types: tuple[UnitTypeSpec, ...]
    terrain_modifiers: tuple[TerrainModifier, ...] = ()
    jamming: JammingSpec = Field(default_factory=JammingSpec)
    naval: NavalSpec = Field(default_factory=NavalSpec)
    msr_repair: RepairSpec = Field(default_factory=RepairSpec)

    @model_validator(mode="after")
    def _normalize_and_check(self) -> OntologyCatalog:
        """정렬·중복·참조 무결성·병종 커버리지를 한 곳에서 검증한다.

        정렬은 해시 안정성 때문이다(N-8). 같은 데이터를 다른 순서로 적어도 같은 카탈로그다.
        """
        capabilities = tuple(sorted(self.capabilities, key=lambda c: c.capability))
        weapons = tuple(sorted(self.weapons, key=lambda w: w.weapon_id))
        unit_types = tuple(sorted(self.unit_types, key=lambda u: u.unit_type))
        modifiers = tuple(sorted(self.terrain_modifiers, key=lambda m: (m.terrain, m.capability)))
        normalized = self.model_copy(
            update={
                "capabilities": capabilities,
                "weapons": weapons,
                "unit_types": unit_types,
                "terrain_modifiers": modifiers,
            }
        )
        normalized._validate_unique()
        normalized._validate_references()
        normalized._validate_coverage()
        return normalized

    def _validate_unique(self) -> None:
        for label, values in (
            ("capability", [c.capability for c in self.capabilities]),
            ("weapon", [w.weapon_id for w in self.weapons]),
            ("unit_type", [u.unit_type for u in self.unit_types]),
            (
                "terrain_modifier",
                [f"{m.terrain}|{m.capability}" for m in self.terrain_modifiers],
            ),
        ):
            if len(set(values)) != len(values):
                raise ValueError(f"duplicate {label} in ontology catalog {self.catalog_id}")

    def _validate_references(self) -> None:
        capabilities = {c.capability for c in self.capabilities}
        weapons = {w.weapon_id: w for w in self.weapons}
        for weapon in self.weapons:
            for countered in weapon.counters:
                if countered not in capabilities:
                    raise ValueError(f"{weapon.weapon_id}: unknown counter {countered}")
        for unit in self.unit_types:
            for weapon_id in unit.weapons:
                if weapon_id not in weapons:
                    raise ValueError(f"{unit.unit_type}: unknown weapon {weapon_id}")
            for capability in unit.capabilities:
                if capability not in capabilities:
                    raise ValueError(f"{unit.unit_type}: unknown capability {capability}")
            for weapon_id in unit.weapons:
                granted = weapons[weapon_id].capability
                if granted not in unit.capabilities:
                    raise ValueError(f"{unit.unit_type}: equips {weapon_id} but lacks {granted}")
        # 능력은 무기로 생길 수도(사격), 무기 없이 붙을 수도 있다(MSR_REPAIR·SPOTTER·RECON_RELAY).
        # 후자는 여기서 강제하지 않는다 — 지원 능력이 사격 능력처럼 취급되면 판정이 틀어진다.
        for modifier in self.terrain_modifiers:
            if modifier.capability not in capabilities:
                raise ValueError(f"terrain modifier for unknown capability {modifier.capability}")

    def _validate_coverage(self) -> None:
        covered = {unit.unit_type for unit in self.unit_types}
        missing = [kind for kind in UNIT_KINDS if kind not in covered]
        if missing:
            raise ValueError(f"unit types not defined in catalog {self.catalog_id}: {missing}")
        if NAVAL_WEAPON_ID not in {weapon.weapon_id for weapon in self.weapons}:
            raise ValueError(f"catalog {self.catalog_id}: missing {NAVAL_WEAPON_ID}")
        for capability in ("DIRECT_FIRE", "INDIRECT_FIRE"):
            granted = any(
                unit.has(capability) and self.weapon_for(unit.unit_type, capability) is not None
                for unit in self.unit_types
            )
            if not granted:
                raise ValueError(f"no unit grants {capability} in catalog {self.catalog_id}")

    # --- 조회 -----------------------------------------------------------------

    def unit_type(self, kind: UnitKind) -> UnitTypeSpec:
        for unit in self.unit_types:
            if unit.unit_type == kind:
                return unit
        raise KeyError(kind)

    def weapon(self, weapon_id: str) -> WeaponSpec:
        for weapon in self.weapons:
            if weapon.weapon_id == weapon_id:
                return weapon
        raise KeyError(weapon_id)

    def capability(self, capability: Capability) -> CapabilitySpec:
        for spec in self.capabilities:
            if spec.capability == capability:
                return spec
        raise KeyError(capability)

    def has_capability(self, kind: UnitKind, capability: Capability) -> bool:
        return self.unit_type(kind).has(capability)

    def weapon_for(self, kind: UnitKind, capability: Capability) -> WeaponSpec | None:
        """그 병종이 그 능력으로 쓰는 주 무기 — 사거리가 가장 긴 것. 없으면 None."""
        spec = self.unit_type(kind)
        candidates = [
            self.weapon(weapon_id)
            for weapon_id in spec.weapons
            if self.weapon(weapon_id).capability == capability
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda weapon: (weapon.range_sectors, weapon.weapon_id))

    def terrain_modifier(
        self, capability: Capability, terrain: Band | None
    ) -> TerrainModifier | None:
        """그 지형대의 능력 보정. 정의가 없으면 None(보정 없음 = 1000)이다."""
        if terrain is None:
            return None
        for modifier in self.terrain_modifiers:
            if modifier.terrain == terrain and modifier.capability == capability:
                return modifier
        return None

    def range_for(self, kind: UnitKind, capability: Capability, terrain: Band | None = None) -> int:
        """병종과 능력의 유효 사거리(sector). 능력이 없으면 0 — '할 수 없다'와 같은 뜻이다."""
        if not self.has_capability(kind, capability):
            return 0
        weapon = self.weapon_for(kind, capability)
        if weapon is None:
            return 0
        modifier = self.terrain_modifier(capability, terrain)
        if modifier is None:
            return weapon.range_sectors
        return weapon.range_sectors * modifier.range_milli // 1000

    def ammo_cost_for(self, kind: UnitKind, capability: Capability) -> int:
        weapon = self.weapon_for(kind, capability)
        return 0 if weapon is None else weapon.ammo_cost

    def damage_for(self, kind: UnitKind, capability: Capability) -> int:
        weapon = self.weapon_for(kind, capability)
        return 0 if weapon is None else weapon.damage

    def effectiveness_for(
        self, kind: UnitKind, capability: Capability, terrain: Band | None = None
    ) -> int:
        """그 병종이 그 지형에서 그 능력을 얼마나 발휘하는가(천분율)."""
        if not self.has_capability(kind, capability):
            return 0
        modifier = self.terrain_modifier(capability, terrain)
        return 1000 if modifier is None else modifier.effectiveness_milli

    def base_power(self, kind: UnitKind) -> int:
        return self.unit_type(kind).base_power

    def speed(self, kind: UnitKind) -> int:
        return self.unit_type(kind).speed_per_100_ticks_milli

    def sensor_range(self, kind: UnitKind) -> int:
        return self.unit_type(kind).sensor_range_sectors

    def naval_weapon(self) -> WeaponSpec:
        return self.weapon(NAVAL_WEAPON_ID)

    def naval_range(self) -> int:
        return self.naval_weapon().range_sectors

    def naval_damage(self) -> int:
        return self.naval_weapon().damage

    def order_kinds_for(self, kind: UnitKind) -> tuple[str, ...]:
        """그 병종이 능력으로 허용되는 명령 종류(정렬). 판정과 프롬프트가 같이 읽는다."""
        spec = self.unit_type(kind)
        allowed = {
            order_kind
            for capability in spec.capabilities
            for order_kind in self.capability(capability).order_kinds
        }
        return tuple(sorted(allowed))

    def relations(self) -> tuple[OntologyRelation, ...]:
        """스펙에서 파생한 관계 그래프. 정렬된 튜플이라 해시·프롬프트가 안정적이다."""
        rows: list[OntologyRelation] = []
        for unit in self.unit_types:
            rows.extend(
                OntologyRelation(subject=unit.unit_type, predicate="EQUIPS", object=weapon_id)
                for weapon_id in unit.weapons
            )
            rows.extend(
                OntologyRelation(
                    subject=unit.unit_type, predicate="HAS_CAPABILITY", object=capability
                )
                for capability in unit.capabilities
            )
        for weapon in self.weapons:
            rows.extend(
                OntologyRelation(subject=weapon.weapon_id, predicate="TARGETS", object=domain)
                for domain in weapon.targets
            )
            rows.extend(
                OntologyRelation(subject=weapon.weapon_id, predicate="COUNTERS", object=capability)
                for capability in weapon.counters
            )
        for spec in self.capabilities:
            rows.extend(
                OntologyRelation(subject=spec.capability, predicate="PERMITS", object=order_kind)
                for order_kind in spec.order_kinds
            )
        return tuple(sorted(rows, key=lambda row: (row.subject, row.predicate, row.object)))

    # --- 지문과 요약 -----------------------------------------------------------

    def canonical_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    def catalog_hash(self) -> str:
        """카탈로그 지문(blake2b, 16바이트). `WorldState` 해시가 이 값을 포함한다."""
        return hashlib.blake2b(self.canonical_json().encode(), digest_size=16).hexdigest()

    def brief(self) -> str:
        """LLM 정적 prefix에 들어가는 온톨로지 요약. **순수 함수** — 같은 카탈로그면 같은 바이트.

        경기 내 불변이므로 캐시 히트율을 깎지 않는다(§3.7). 모델이 `WRONG_PLATFORM`·
        `OUT_OF_RANGE`를 내지 않도록 능력·사거리·제약을 먼저 보여 준다.

        **토큰 상한 165**(설계 §7.1·§7.3 L0). v0.1 요약은 344토큰이었다 — 병종마다 `power`(엔진
        판정용, 명령 정당성과 무관)를 적고, 무기 7종을 한 줄씩 나열하고, 상성을 무기 id로 적었기
        때문이다. 지금은 중복을 접는다.

        - 병종 1행: 사거리(직사·간접)·센서·능력. `power`는 뺀다.
        - 무기 표 → **능력→표적 영역 1줄** + **상성 1줄**(무기 id가 아니라 능력 이름으로 —
          모델은 무기를 고르지 않고 능력을 쓴다).
        - 지형은 기본값(100%)이 아닌 보정만, MSR 복구·함포는 한 줄.
        """
        lines: list[str] = [
            f"CATALOG {self.catalog_id} (hash {self.catalog_hash()[:12]})",
            "UNIT TYPES: range in sectors; missing = cannot",
        ]
        redundant = {"DIRECT_FIRE", "INDIRECT_FIRE", "SPOTTER"}
        for unit in self.unit_types:
            stats: list[str] = []
            direct = self.range_for(unit.unit_type, "DIRECT_FIRE")
            indirect = self.range_for(unit.unit_type, "INDIRECT_FIRE")
            if direct:
                stats.append(f"direct {direct}")
            if indirect:
                stats.append(f"indirect {indirect}")
            stats.append(f"sensor {unit.sensor_range_sectors}")
            abilities: list[str] = []
            for capability in unit.capabilities:
                if capability in redundant:
                    continue
                if capability in ("JAMMING", "AIR_DEFENSE"):
                    abilities.append(f"{capability}({self.range_for(unit.unit_type, capability)})")
                else:
                    abilities.append(capability)
            row = f"- {unit.unit_type}: {', '.join(stats)}"
            if abilities:
                row += f"; {', '.join(abilities)}"
            lines.append(row)
        targets = self._target_line()
        if targets:
            lines.append(targets)
        counters = self._counter_line()
        if counters:
            lines.append(counters)
        terrain = self._terrain_line()
        if terrain:
            lines.append(terrain)
        lines.append(
            f"MSR_REPAIR: ENGINEER within {self.msr_repair.engineer_radius_sectors} adds "
            f"{self.msr_repair.bonus_per_tick}/tick"
        )
        lines.append(f"NAVAL: gunfire x<={self.naval.gunline_x + self.naval_range()} H_HOUR")
        return "\n".join(lines)

    def _target_line(self) -> str:
        """무기 표 → `능력->표적 영역` 한 줄. 같은 영역을 쓰는 능력은 `/`로 묶는다."""
        domains: dict[str, list[str]] = {}
        for weapon in self.weapons:
            domains.setdefault(weapon.capability, [])
            for target in weapon.targets:
                if target not in domains[weapon.capability]:
                    domains[weapon.capability].append(target)
        grouped: dict[tuple[str, ...], list[str]] = {}
        for capability in sorted(domains):
            grouped.setdefault(tuple(domains[capability]), []).append(capability)
        parts = [
            f"{'/'.join(_short(cap) for cap in caps)}->{'/'.join(area)}"
            for area, caps in grouped.items()
            if area
        ]
        return "TARGETS: " + ", ".join(parts) if parts else ""

    def _counter_line(self) -> str:
        """상성 1줄. 무기 id를 능력 이름으로 바꿔 적는다 — 모델은 능력만 고른다."""
        capability_of = {weapon.weapon_id: weapon.capability for weapon in self.weapons}
        countered: dict[str, list[str]] = {}
        for row in self.relations():
            if row.predicate != "COUNTERS":
                continue
            capability = _short(capability_of.get(row.subject, row.subject))
            countered.setdefault(row.object, [])
            if capability not in countered[row.object]:
                countered[row.object].append(capability)
        parts = [f"COUNTERS {obj}: {'/'.join(caps)}" for obj, caps in countered.items()]
        return "; ".join(parts)

    def _terrain_line(self) -> str:
        """지형 보정 1줄 — 기본값(100%)이 아닌 것만. 없으면 빈 문자열(줄을 만들지 않는다)."""
        parts: list[str] = []
        for modifier in self.terrain_modifiers:
            if modifier.range_milli == 1000 and modifier.effectiveness_milli == 1000:
                continue
            detail = f"{modifier.terrain} {modifier.capability}"
            if modifier.range_milli != 1000:
                detail += f" range {modifier.range_milli // 10}%"
            detail += f" effect {modifier.effectiveness_milli // 10}%"
            parts.append(detail)
        return f"TERRAIN: {', '.join(parts)} (else 100%)" if parts else ""


def _short(capability: str) -> str:
    """능력 이름을 요약용으로 줄인다 — `DIRECT_FIRE`→`DIRECT`, `AIR_DEFENSE`는 그대로.

    `_FIRE` 접미사만 떼는 규칙 하나뿐이다(새 능력이 와도 규칙이 늘지 않는다).
    """
    return capability.removesuffix("_FIRE")


def unit_power_of(strength: int, morale: int, suppression: int, base_power: int) -> int:
    """전투력 = 편성률 * 기본전투력 * 사기 * (1-억제) — 전부 정수 연산(§2.4)."""
    if strength <= 0:
        return 0
    morale_factor = 500 + morale // 2  # 500..1000
    suppression_factor = 1000 - suppression // 2  # 500..1000
    return strength * base_power * morale_factor * suppression_factor // 1_000_000_000
