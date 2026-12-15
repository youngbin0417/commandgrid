/** 테스트 픽스처 — 서버가 보내는 모양 그대로의 최소 매치 하나. */

import type {
  EventMessage,
  MapPayload,
  SectorTuple,
  Side,
  StateMessage,
  UnitKind,
  UnitView,
} from '../src/protocol';

export function makeUnit(
  unitId: string,
  side: Side,
  kind: UnitKind,
  sector: SectorTuple,
  overrides: Partial<UnitView> = {},
): UnitView {
  return {
    unit_id: unitId,
    name: unitId,
    side,
    kind,
    formation_id: side === 'BLUE' ? 'BLU-FMN-01' : 'RED-FMN-01',
    sector,
    waypoint: null,
    strength: 900,
    morale: 700,
    ammo: 800,
    fuel: 900,
    suppression: 0,
    comms: 'LINKED',
    task: 'HOLD',
    posture: 'IDLE',
    control: 'AI',
    rounds_fired: 0,
    ...overrides,
  };
}

export function makeMap(): MapPayload {
  const cells = [];
  for (let y = 0; y < 20; y += 1) {
    for (let x = 0; x < 32; x += 1) {
      const band = x < 7 ? 'COASTAL' : x < 15 ? 'VALLEY_ROAD' : 'RIDGE';
      cells.push({
        band,
        elevation: band === 'RIDGE' ? 2 + ((x + y) % 2) : band === 'VALLEY_ROAD' ? 1 : 0,
        road: band === 'VALLEY_ROAD' && y >= 8 && y <= 10,
        passable: x >= 2,
        supply_node: null,
      } as const);
    }
  }
  return {
    match_id: 'm-test-fixture',
    scenario_id: 'sc-east-coast-01',
    seed: 7,
    protocol_version: 1,
    static_context_id: 'abc123',
    grid: { width: 32, height: 20, sector_m: 500 },
    tick_ms: 100,
    time_limit_ticks: 27_000,
    beachhead_ticks: 6_000,
    terrain: {
      width: 32,
      height: 20,
      cells,
      bands: ['COASTAL', 'VALLEY_ROAD', 'RIDGE'],
      max_elevation: 3,
      hash: 'terrain-hash',
    },
    objectives: [
      {
        objective_id: 'OBJ-BH-01',
        label: 'A',
        name: '해안 교두보',
        sector: [4, 9],
        weight: 2,
      },
      {
        objective_id: 'OBJ-RG-02',
        label: 'B',
        name: '고지 342',
        sector: [22, 9],
        weight: 5,
      },
    ],
    supply: [
      {
        route_id: 'msr-blue-lz',
        side: 'BLUE',
        mode: 'SEALIFT',
        origin: [1, 9],
        destination: [4, 9],
        segments: [
          { segment_id: 'seg-lz-a', a: [1, 9], b: [3, 9], capacity: 900 },
          { segment_id: 'seg-lz-b', a: [3, 9], b: [4, 9], capacity: 900 },
        ],
      },
    ],
    airspace: [
      { sector: [20, 9], control: 'OWN' },
      { sector: [10, 9], control: 'CONTESTED' },
    ],
  };
}

export function makeState(overrides: Partial<StateMessage> = {}): StateMessage {
  return {
    type: 'state',
    match_id: 'm-test-fixture',
    tick: 0,
    phase: 'H_HOUR',
    winner: null,
    score: { BLUE: 0, RED: 0 },
    time_limit_ticks: 27_000,
    beachhead_ticks: 6_000,
    view: 'spectator',
    side: 'BLUE',
    units: [
      makeUnit('BLU-INF-101', 'BLUE', 'INFANTRY', [4, 8]),
      makeUnit('BLU-ART-101', 'BLUE', 'ARTILLERY', [5, 9], { kind: 'ARTILLERY' }),
      makeUnit('BLU-EW-101', 'BLUE', 'EW', [5, 11], { kind: 'EW' }),
      makeUnit('BLU-SUP-101', 'BLUE', 'SUPPLY', [3, 7], { kind: 'SUPPLY' }),
      makeUnit('RED-INF-201', 'RED', 'INFANTRY', [20, 8]),
      makeUnit('RED-SAM-201', 'RED', 'SAM', [22, 11], { kind: 'SAM' }),
    ],
    contacts: [
      {
        owner: 'BLUE',
        track_id: 'T-001',
        kind_guess: 'INFANTRY',
        sector: [20, 8],
        uncertainty: 1,
        confidence: 700,
        age_ticks: 10,
      },
    ],
    objectives: [
      {
        objective_id: 'OBJ-BH-01',
        label: 'A',
        name: '해안 교두보',
        sector: [4, 9],
        weight: 2,
        holder: 'BLUE',
        held_ticks: 300,
        required_hold_ticks: 600,
        hold_victory: false,
        ever_contested: true,
      },
      {
        objective_id: 'OBJ-RG-02',
        label: 'B',
        name: '고지 342',
        sector: [22, 9],
        weight: 5,
        holder: 'RED',
        held_ticks: 120,
        required_hold_ticks: 600,
        hold_victory: true,
        ever_contested: false,
      },
    ],
    supply: [
      {
        side: 'BLUE',
        route_id: 'msr-blue-lz',
        mode: 'SEALIFT',
        status: 'DEGRADED',
        throughput: 450,
        uptime_ratio_milli: 900,
        origin: [1, 9],
        destination: [4, 9],
        severed_since: null,
        segments: [
          {
            segment_id: 'seg-lz-a',
            a: [1, 9],
            b: [3, 9],
            capacity: 900,
            interdiction: 500,
            throughput: 450,
          },
        ],
      },
    ],
    sorties: [
      {
        sortie_id: 'BLU-AIR-001',
        side: 'BLUE',
        role: 'AEW',
        sector: [6, 6],
        state: 'ON_STATION',
        fuel: 800,
        station_ticks: 100,
        kills: 0,
        mission: 'STATION',
      },
    ],
    jammers: [{ side: 'RED', sector: [18, 9], radius: 4, strength: 850 }],
    threat_rings: [{ side: 'BLUE', sector: [4, 11], radius: 4, source: 'unit' }],
    human_controlled: [],
    human_locks: [],
    ...overrides,
  };
}

export function makeEvent(
  kind: EventMessage['kind'],
  tick: number,
  sector: SectorTuple | null = [10, 10],
  summary = '',
  eventId = `evt-${String(tick).padStart(6, '0')}-0000`,
): EventMessage {
  return {
    type: 'event',
    tick,
    event_id: eventId,
    kind,
    side: 'BLUE',
    sector,
    summary,
    magnitude: 6,
  };
}
