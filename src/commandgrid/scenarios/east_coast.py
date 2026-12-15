from __future__ import annotations

from ..core.air import AirPool, AirspaceCell, Sortie
from ..core.balance import TUNED
from ..core.comms import Jammer
from ..core.ids import GRID_H, GRID_W, Sector
from ..core.intent import DEFAULT_FALLBACK, CommanderIntent, ObjectiveDirective
from ..core.supply import SupplyRoute, SupplySegment
from ..core.terrain import Band, TerrainCell, TerrainMap
from ..core.units import Formation, Unit
from ..core.world import Objective, WorldState
from .ontology import DEFAULT_CATALOG


def _band(x: int) -> Band:
    if x < 2:
        return "COASTAL"
    if x < 7:
        return "COASTAL"
    if x < 15:
        return "VALLEY_ROAD"
    return "RIDGE"


def build_terrain(seed: int = 7) -> TerrainMap:
    cells: list[TerrainCell] = []
    for y in range(GRID_H):
        for x in range(GRID_W):
            if x < 2:
                cells.append(TerrainCell(band="COASTAL", elevation=0, passable=False))
                continue
            band = _band(x)
            if band == "RIDGE":
                elevation = 2 + ((x * 7 + y * 13 + seed) % 2)
            elif band == "VALLEY_ROAD":
                elevation = 1
            else:
                elevation = 0 if x < 5 else 1
            road = band == "VALLEY_ROAD" and 8 <= y <= 10
            cells.append(TerrainCell(band=band, elevation=elevation, road=road))
    return TerrainMap(cells=tuple(cells))


def build_beachhead_scenario(seed: int = 7) -> WorldState:
    """대표 시나리오 ① 「동해안 상륙 및 산악 능선 돌파전」의 최소 편성."""
    terrain = build_terrain(seed)
    units = [
        Unit(
            unit_id="BLU-INF-101",
            formation_id="BLU-FMN-01",
            side="BLUE",
            kind="INFANTRY",
            name="1중대",
            sector=Sector(x=4, y=8),
        ),
        Unit(
            unit_id="BLU-INF-102",
            formation_id="BLU-FMN-01",
            side="BLUE",
            kind="INFANTRY",
            name="2중대",
            sector=Sector(x=4, y=10),
        ),
        Unit(
            unit_id="BLU-ARM-101",
            formation_id="BLU-FMN-01",
            side="BLUE",
            kind="ARMOR",
            name="전차중대",
            sector=Sector(x=3, y=9),
        ),
        Unit(
            unit_id="BLU-ART-101",
            formation_id="BLU-FMN-01",
            side="BLUE",
            kind="ARTILLERY",
            name="포병대",
            sector=Sector(x=5, y=9),
            ammo=1000,
        ),
        Unit(
            unit_id="BLU-REC-101",
            formation_id="BLU-FMN-01",
            side="BLUE",
            kind="RECON",
            name="수색소대",
            sector=Sector(x=5, y=7),
        ),
        Unit(
            unit_id="BLU-SAM-101",
            formation_id="BLU-FMN-01",
            side="BLUE",
            kind="SAM",
            name="방공포대",
            sector=Sector(x=4, y=11),
        ),
        Unit(
            unit_id="BLU-ENG-101",
            formation_id="BLU-FMN-01",
            side="BLUE",
            kind="ENGINEER",
            name="공병중대",
            sector=Sector(x=3, y=11),
        ),
        Unit(
            unit_id="BLU-SUP-101",
            formation_id="BLU-FMN-01",
            side="BLUE",
            kind="SUPPLY",
            name="보급중대",
            sector=Sector(x=3, y=7),
        ),
        Unit(
            unit_id="BLU-INF-103",
            formation_id="BLU-FMN-01",
            side="BLUE",
            kind="INFANTRY",
            name="3중대",
            sector=Sector(x=4, y=9),
        ),
        Unit(
            unit_id="BLU-EW-101",
            formation_id="BLU-FMN-01",
            side="BLUE",
            kind="EW",
            name="전자전중대",
            sector=Sector(x=5, y=11),
        ),
        Unit(
            unit_id="RED-INF-201",
            formation_id="RED-FMN-01",
            side="RED",
            kind="INFANTRY",
            name="1중대",
            sector=Sector(x=20, y=8),
        ),
        Unit(
            unit_id="RED-INF-202",
            formation_id="RED-FMN-01",
            side="RED",
            kind="INFANTRY",
            name="2중대",
            sector=Sector(x=20, y=10),
        ),
        Unit(
            unit_id="RED-ARM-201",
            formation_id="RED-FMN-01",
            side="RED",
            kind="ARMOR",
            name="전차중대",
            sector=Sector(x=21, y=9),
        ),
        Unit(
            unit_id="RED-ART-201",
            formation_id="RED-FMN-01",
            side="RED",
            kind="ARTILLERY",
            name="포병대",
            sector=Sector(x=24, y=9),
            ammo=1000,
        ),
        Unit(
            unit_id="RED-REC-201",
            formation_id="RED-FMN-01",
            side="RED",
            kind="RECON",
            name="수색소대",
            sector=Sector(x=19, y=7),
        ),
        Unit(
            unit_id="RED-SAM-201",
            formation_id="RED-FMN-01",
            side="RED",
            kind="SAM",
            name="방공포대",
            sector=Sector(x=22, y=11),
        ),
        Unit(
            unit_id="RED-ENG-201",
            formation_id="RED-FMN-01",
            side="RED",
            kind="ENGINEER",
            name="공병중대",
            sector=Sector(x=23, y=11),
        ),
        Unit(
            unit_id="RED-SUP-201",
            formation_id="RED-FMN-01",
            side="RED",
            kind="SUPPLY",
            name="보급중대",
            sector=Sector(x=25, y=7),
        ),
        Unit(
            unit_id="RED-EW-201",
            formation_id="RED-FMN-01",
            side="RED",
            kind="EW",
            name="전자전중대",
            sector=Sector(x=18, y=9),
        ),
    ]
    formations = [
        Formation(
            formation_id="BLU-FMN-01",
            side="BLUE",
            name="1대대",
            sector=Sector(x=4, y=9),
            unit_ids=tuple(u.unit_id for u in units if u.side == "BLUE"),
        ),
        Formation(
            formation_id="RED-FMN-01",
            side="RED",
            name="342고지 수비대대",
            sector=Sector(x=21, y=9),
            unit_ids=tuple(u.unit_id for u in units if u.side == "RED"),
        ),
    ]
    supply = [
        SupplyRoute(
            route_id="msr-blue-lz",
            side="BLUE",
            mode="SEALIFT",
            origin=Sector(x=1, y=9),
            destination=Sector(x=4, y=9),
            segments=(
                SupplySegment(
                    segment_id="seg-lz-a",
                    a=Sector(x=1, y=9),
                    b=Sector(x=3, y=9),
                    capacity=900,
                ),
                SupplySegment(
                    segment_id="seg-lz-b",
                    a=Sector(x=3, y=9),
                    b=Sector(x=4, y=9),
                    capacity=900,
                ),
            ),
        ),
        SupplyRoute(
            route_id="msr-red-road",
            side="RED",
            mode="ROAD",
            origin=Sector(x=31, y=9),
            destination=Sector(x=22, y=9),
            segments=(
                SupplySegment(
                    segment_id="seg-rd-a",
                    a=Sector(x=31, y=9),
                    b=Sector(x=27, y=9),
                    capacity=1000,
                ),
                SupplySegment(
                    segment_id="seg-rd-b",
                    a=Sector(x=27, y=9),
                    b=Sector(x=22, y=9),
                    capacity=800,
                ),
            ),
        ),
    ]
    objectives = [
        Objective(
            objective_id="OBJ-BH-01",
            name="해안 교두보",
            sector=Sector(x=4, y=9),
            weight=2,
        ),
        Objective(
            objective_id="OBJ-RG-02",
            name="고지 342",
            sector=Sector(x=22, y=9),
            weight=5,
        ),
    ]
    intents = [
        CommanderIntent(
            intent_id="int-000000-001",
            side="BLUE",
            issued_at_tick=0,
            valid_until_tick=6000,
            main_effort=Sector(x=22, y=9),
            objectives=(ObjectiveDirective(objective_id="OBJ-RG-02", weight=5, hold_ticks=600),),
            msr_priority="HIGH",
            air_priority="ISR",
            constraints=("계곡 도로 단독 돌파 금지", "SAM 제거 전 CAS 투입 금지"),
            fallback_policy=DEFAULT_FALLBACK,
            authority="BOT",
        ),
        CommanderIntent(
            intent_id="int-000000-002",
            side="RED",
            issued_at_tick=0,
            valid_until_tick=6000,
            main_effort=Sector(x=22, y=9),
            objectives=(ObjectiveDirective(objective_id="OBJ-RG-02", weight=5, hold_ticks=600),),
            msr_priority="NORMAL",
            air_priority="CAP",
            constraints=("교두보 상실 시 342고지 사수",),
            fallback_policy="통신 두절 시 현 방어진지 사수, 역습은 상급 의도 확인 후 시행.",
            authority="BOT",
        ),
    ]
    sorties = (
        Sortie(
            sortie_id="BLU-AIR-001",
            side="BLUE",
            role="AEW",
            sector=Sector(x=6, y=6),
            fuel=1000,
        ),
        Sortie(
            sortie_id="RED-AIR-001",
            side="RED",
            role="AEW",
            sector=Sector(x=28, y=6),
            fuel=1000,
        ),
    )
    airspace = tuple(
        AirspaceCell(sector=Sector(x=x, y=y), control="OWN" if x >= 16 else "CONTESTED")
        for x in range(16, 26)
        for y in (7, 8, 9, 10, 11)
    )
    return WorldState(
        match_id="m-demo-beachhead",
        balance=TUNED,
        scenario_id="sc-east-coast-01",
        seed=seed,
        terrain=terrain,
        units=tuple(units),
        formations=tuple(formations),
        supply=tuple(supply),
        jammers=(
            Jammer(
                jammer_id="RED-EW-201",
                side="RED",
                sector=Sector(x=18, y=9),
                radius=4,
                strength=850,
            ),
        ),
        sorties=sorties,
        air_pools=(
            AirPool(side="BLUE", ready={"ISR": 2, "AEW": 1, "CAP": 2, "CAS": 2}),
            AirPool(side="RED", ready={"ISR": 2, "AEW": 1, "CAP": 3, "CAS": 2}),
        ),
        airspace=airspace,
        objectives=tuple(objectives),
        intents=tuple(intents),
        contact_memory=(),
        naval_rounds={"BLUE": 6, "RED": 2},
        ontology=DEFAULT_CATALOG,
    )
