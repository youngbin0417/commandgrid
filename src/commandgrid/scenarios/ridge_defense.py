"""시나리오 ② 「산악 능선 방어전」 — 카탈로그를 공유하는 두 번째 전장 (엔진 변경 0).

`sc-east-coast-01`은 BLUE가 바다에서 올라와 능선을 뚫는 공격전이다. 이 시나리오는 **같은
엔진·같은 온톨로지 카탈로그**로 방향을 뒤집는다: BLUE가 주 능선을 지키고 RED가 계곡과 협로로
밀고 올라온다. 엔진에 시나리오 이름을 아는 코드는 없다 — 데이터만 다르다(§2.7, §9.4).

- 상륙 없음: `phase="INLAND"`, 함포 예산 0, 해병 없음. 그래도 `MARINE` 병종은 카탈로그에 있다.
- 지형: 서쪽 계곡(기동 우세) → 전방 능선(관측 우세) → 협로(병목) → 주 능선(방어 우위).
- 승리: 주 능선 통과점(`OBJ-RG-02`)을 60초 연속 유지하거나 제한 시간 종료 시 점수 우위.
"""

from __future__ import annotations

from ..core.air import AirPool, AirspaceCell, Sortie
from ..core.balance import TUNED
from ..core.comms import Jammer
from ..core.ids import GRID_H, GRID_W, Sector, Side
from ..core.intent import DEFAULT_FALLBACK, CommanderIntent, ObjectiveDirective
from ..core.ontology import UnitKind
from ..core.supply import SupplyRoute, SupplySegment
from ..core.terrain import Band, TerrainCell, TerrainMap
from ..core.units import Formation, Unit
from ..core.world import Objective, WorldState
from .ontology import DEFAULT_CATALOG

#: 공격군(RED)이 진짜 공격군이다 — `TUNED`의 공격 배율 진영만 바꾼 사본을 쓴다.
RIDGE_BALANCE = TUNED.model_copy(update={"assault_side": "RED"})


def _band(x: int) -> Band:
    """x축 지형대: 서쪽 계곡 → 전방 능선 → 협로 → 주 능선 → 후방 계곡."""
    if x < 9:
        return "VALLEY_ROAD"
    if x < 12:
        return "RIDGE"
    if x < 15:
        return "VALLEY_ROAD"
    if x < 24:
        return "RIDGE"
    return "VALLEY_ROAD"


def build_ridge_terrain(seed: int = 7) -> TerrainMap:
    """능선 2개 + 그 사이 협로. 도로는 계곡대의 y=9,10만이다(병목)."""
    cells: list[TerrainCell] = []
    for y in range(GRID_H):
        for x in range(GRID_W):
            band = _band(x)
            if band == "RIDGE":
                elevation = 2 + ((x * 7 + y * 13 + seed) % 2)
            elif band == "VALLEY_ROAD":
                elevation = 1
            else:  # pragma: no cover - Band는 세 값뿐이다
                elevation = 1
            road = band == "VALLEY_ROAD" and 9 <= y <= 10
            cells.append(TerrainCell(band=band, elevation=elevation, road=road))
    return TerrainMap(cells=tuple(cells))


def _unit(
    unit_id: str,
    formation_id: str,
    side: Side,
    kind: UnitKind,
    name: str,
    x: int,
    y: int,
    *,
    ammo: int = 800,
) -> Unit:
    return Unit(
        unit_id=unit_id,
        formation_id=formation_id,
        side=side,
        kind=kind,
        name=name,
        sector=Sector(x=x, y=y),
        ammo=ammo,
    )


def build_ridge_defense_scenario(seed: int = 7) -> WorldState:
    """시나리오 ②의 최소 편성 — BLUE 10부대 방어, RED 10부대 공격."""
    terrain = build_ridge_terrain(seed)
    units = [
        # BLUE — 주 능선 방어
        _unit("BLU-INF-101", "BLU-FMN-01", "BLUE", "INFANTRY", "1중대", 20, 8),
        _unit("BLU-INF-102", "BLU-FMN-01", "BLUE", "INFANTRY", "2중대", 20, 11),
        _unit("BLU-INF-103", "BLU-FMN-01", "BLUE", "INFANTRY", "3중대", 19, 9),
        _unit("BLU-ARM-101", "BLU-FMN-01", "BLUE", "ARMOR", "전차중대", 21, 10),
        _unit("BLU-ART-101", "BLU-FMN-01", "BLUE", "ARTILLERY", "포병대", 23, 9, ammo=1000),
        _unit("BLU-REC-101", "BLU-FMN-01", "BLUE", "RECON", "수색소대", 17, 7),
        _unit("BLU-SAM-101", "BLU-FMN-01", "BLUE", "SAM", "방공포대", 22, 12),
        _unit("BLU-ENG-101", "BLU-FMN-01", "BLUE", "ENGINEER", "공병중대", 24, 11),
        _unit("BLU-SUP-101", "BLU-FMN-01", "BLUE", "SUPPLY", "보급중대", 25, 8),
        _unit("BLU-EW-101", "BLU-FMN-01", "BLUE", "EW", "전자전중대", 22, 6),
        # RED — 계곡 접근·협로 돌파
        _unit("RED-INF-201", "RED-FMN-01", "RED", "INFANTRY", "1중대", 4, 8),
        _unit("RED-INF-202", "RED-FMN-01", "RED", "INFANTRY", "2중대", 4, 11),
        _unit("RED-INF-203", "RED-FMN-01", "RED", "INFANTRY", "3중대", 5, 9),
        _unit("RED-ARM-201", "RED-FMN-01", "RED", "ARMOR", "전차중대", 3, 9),
        _unit("RED-ART-201", "RED-FMN-01", "RED", "ARTILLERY", "포병대", 6, 9, ammo=1000),
        _unit("RED-REC-201", "RED-FMN-01", "RED", "RECON", "수색소대", 7, 7),
        _unit("RED-SAM-201", "RED-FMN-01", "RED", "SAM", "방공포대", 5, 12),
        _unit("RED-ENG-201", "RED-FMN-01", "RED", "ENGINEER", "공병중대", 6, 11),
        _unit("RED-SUP-201", "RED-FMN-01", "RED", "SUPPLY", "보급중대", 3, 7),
        _unit("RED-EW-201", "RED-FMN-01", "RED", "EW", "전자전중대", 7, 10),
    ]
    formations = [
        Formation(
            formation_id="BLU-FMN-01",
            side="BLUE",
            name="능선 방어대대",
            sector=Sector(x=21, y=9),
            unit_ids=tuple(u.unit_id for u in units if u.side == "BLUE"),
        ),
        Formation(
            formation_id="RED-FMN-01",
            side="RED",
            name="돌파 대대",
            sector=Sector(x=5, y=9),
            unit_ids=tuple(u.unit_id for u in units if u.side == "RED"),
        ),
    ]
    supply = [
        SupplyRoute(
            route_id="msr-blue-rear",
            side="BLUE",
            mode="ROAD",
            origin=Sector(x=31, y=9),
            destination=Sector(x=22, y=9),
            segments=(
                SupplySegment(
                    segment_id="seg-rear-a",
                    a=Sector(x=31, y=9),
                    b=Sector(x=27, y=9),
                    capacity=1000,
                ),
                SupplySegment(
                    segment_id="seg-rear-b",
                    a=Sector(x=27, y=9),
                    b=Sector(x=22, y=9),
                    capacity=800,
                ),
            ),
        ),
        SupplyRoute(
            route_id="msr-red-valley",
            side="RED",
            mode="ROAD",
            origin=Sector(x=0, y=9),
            destination=Sector(x=8, y=9),
            segments=(
                SupplySegment(
                    segment_id="seg-val-a",
                    a=Sector(x=0, y=9),
                    b=Sector(x=5, y=9),
                    capacity=900,
                ),
                SupplySegment(
                    segment_id="seg-val-b",
                    a=Sector(x=5, y=9),
                    b=Sector(x=8, y=9),
                    capacity=900,
                ),
            ),
        ),
    ]
    objectives = [
        Objective(
            objective_id="OBJ-RG-01",
            name="전방 능선",
            sector=Sector(x=10, y=9),
            weight=3,
        ),
        Objective(
            objective_id="OBJ-RG-02",
            name="주 능선 통과점",
            sector=Sector(x=19, y=9),
            weight=5,
            hold_victory=True,
            required_hold_ticks=600,
        ),
    ]
    intents = [
        CommanderIntent(
            intent_id="int-000000-001",
            side="BLUE",
            issued_at_tick=0,
            valid_until_tick=27_000,
            main_effort=Sector(x=19, y=9),
            objectives=(ObjectiveDirective(objective_id="OBJ-RG-02", weight=5, hold_ticks=600),),
            msr_priority="HIGH",
            air_priority="ISR",
            constraints=("협로 단독 역습 금지", "전방 능선 상실 시 주 능선 사수"),
            fallback_policy=DEFAULT_FALLBACK,
            authority="BOT",
        ),
        CommanderIntent(
            intent_id="int-000000-002",
            side="RED",
            issued_at_tick=0,
            valid_until_tick=27_000,
            main_effort=Sector(x=19, y=9),
            objectives=(ObjectiveDirective(objective_id="OBJ-RG-02", weight=5, hold_ticks=600),),
            msr_priority="NORMAL",
            air_priority="CAP",
            constraints=("전방 능선 점령 전 협로 진입 금지",),
            fallback_policy="통신 두절 시 현 공격축 유지, 역습은 상급 의도 확인 후 시행.",
            authority="BOT",
        ),
    ]
    sorties = (
        Sortie(
            sortie_id="BLU-AIR-001",
            side="BLUE",
            role="AEW",
            sector=Sector(x=20, y=5),
            fuel=1000,
        ),
        Sortie(
            sortie_id="RED-AIR-001",
            side="RED",
            role="AEW",
            sector=Sector(x=8, y=5),
            fuel=1000,
        ),
    )
    airspace = tuple(
        AirspaceCell(sector=Sector(x=x, y=y), control="OWN" if x >= 16 else "CONTESTED")
        for x in range(9, 20)
        for y in (7, 8, 9, 10, 11)
    )
    return WorldState(
        match_id="m-demo-ridge",
        balance=RIDGE_BALANCE,
        scenario_id="sc-ridge-defense-01",
        seed=seed,
        phase="INLAND",
        beachhead_ticks=0,
        terrain=terrain,
        units=tuple(units),
        formations=tuple(formations),
        supply=tuple(supply),
        jammers=(
            Jammer(
                jammer_id="RED-EW-201",
                side="RED",
                sector=Sector(x=7, y=10),
                radius=3,
                strength=850,
            ),
        ),
        sorties=sorties,
        air_pools=(
            AirPool(side="BLUE", ready={"ISR": 2, "AEW": 1, "CAP": 2, "CAS": 2}),
            AirPool(side="RED", ready={"ISR": 2, "AEW": 1, "CAP": 2, "CAS": 2}),
        ),
        airspace=airspace,
        objectives=tuple(objectives),
        intents=tuple(intents),
        contact_memory=(),
        naval_rounds={"BLUE": 0, "RED": 0},
        ontology=DEFAULT_CATALOG,
    )
