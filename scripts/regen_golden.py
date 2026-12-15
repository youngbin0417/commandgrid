"""결정론 기준선(`golden/*.json`)을 다시 만든다. 계수·카탈로그·규칙을 의도적으로 바꿨을 때만.

사용:
    uv run python scripts/regen_golden.py           # 기준선이 실제로 달라졌는지 확인 + 갱신
    uv run python scripts/regen_golden.py --check   # 갱신하지 않고 비교만(CI용)

기준선은 **시나리오마다** 따로 둔다:

- `golden/hashes.json` — `sc-east-coast-01`, 600틱 룰봇 매치 (seed 7, 11)
- `golden/ridge-defense.json` — `sc-ridge-defense-01`, 600틱 룰봇 매치 (seed 7, 11)

해시가 바뀌는 변경(카탈로그 수치·틱 순서·계수)은 PR 본문에 이유를 적고 이 파일을 갱신한다
(AGENTS §6.4).
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path

from commandgrid.agents import RuleBotAdapter
from commandgrid.core.snapshot import build_snapshot
from commandgrid.core.tick import step
from commandgrid.core.world import WorldState
from commandgrid.scenarios import build_beachhead_scenario, build_ridge_defense_scenario

ROOT = Path(__file__).resolve().parents[1]
SEEDS = (7, 11)
TICKS = 600

FACTORIES: dict[str, tuple[str, Callable[..., WorldState]]] = {
    "hashes.json": ("sc-east-coast-01", build_beachhead_scenario),
    "ridge-defense.json": ("sc-ridge-defense-01", build_ridge_defense_scenario),
}


def run(seed: int, factory: Callable[..., WorldState]) -> tuple[str, list[str]]:
    world = factory(seed=seed)
    bots = {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}
    hashes: list[str] = []
    for _ in range(TICKS):
        orders = []
        for side in ("BLUE", "RED"):
            if world.tick % 100 == 0:
                orders.extend(bots[side].observe(build_snapshot(world, side, "COMMANDER")))
            if world.tick % 10 == 0:
                orders.extend(bots[side].observe(build_snapshot(world, side, "BATTALION")))
        world = step(world, orders)
        if world.tick % 100 == 0:
            hashes.append(world.state_hash())
        if world.phase == "ENDED":
            break
    return world.state_hash(), hashes


def main(argv: list[str]) -> int:
    check = "--check" in argv
    drifted = 0
    for name, (scenario, factory) in sorted(FACTORIES.items()):
        payload = {}
        for seed in SEEDS:
            final, series = run(seed, factory)
            payload[str(seed)] = {"final_hash": final, "every_100_ticks": series}
        path = ROOT / "golden" / name
        text = json.dumps(payload, indent=2) + "\n"
        if check:
            current = path.read_text() if path.exists() else ""
            status = "OK  " if current == text else "DIFF"
            if current != text:
                drifted += 1
            print(f"{status} {name} ({scenario})")
            continue
        path.write_text(text)
        print(f"WROTE {name} ({scenario})")
        for seed, entry in payload.items():
            print(f"  seed {seed}: {entry['final_hash']}")
    if check and drifted:
        print(f"{drifted} golden file(s) drifted — regenerate with scripts/regen_golden.py")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
