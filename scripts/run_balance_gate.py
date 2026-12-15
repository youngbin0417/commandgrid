"""P1-8 밸런스 게이트 실행기: 룰봇 n=20 시드 전장 완주 → `evals/balance.json`.

사용: `uv run python scripts/run_balance_gate.py [n] [limit_ticks]`
시나리오가 고정한 `WorldState.balance`(TUNED) 계수를 그대로 쓴다. 결정적이다.
"""

from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from commandgrid.agents import RuleBotAdapter
from commandgrid.core.snapshot import build_snapshot
from commandgrid.core.tick import step
from commandgrid.scenarios import build_beachhead_scenario

OUT = Path(__file__).resolve().parents[1] / "evals" / "balance.json"


def run_seed(args: tuple[int, int]) -> dict[str, object]:
    seed, limit = args
    world = build_beachhead_scenario(seed=seed)
    bots = {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}
    t0 = time.perf_counter()
    while world.phase != "ENDED" and world.tick < limit:
        batch = []
        for side in ("BLUE", "RED"):
            if world.tick % 100 == 0:
                batch.extend(bots[side].observe(build_snapshot(world, side, "COMMANDER")))
            if world.tick % 10 == 0:
                batch.extend(bots[side].observe(build_snapshot(world, side, "BATTALION")))
        world = step(world, batch)
    elapsed = time.perf_counter() - t0
    blue_alive = sum(1 for u in world.units if u.side == "BLUE" and u.alive)
    red_alive = sum(1 for u in world.units if u.side == "RED" and u.alive)
    # 시간 상한 도달 시 §2.8 점수 규칙, 전멸 시 생존 측 승리(엔진 P6 규칙과 동일).
    if world.winner is not None:
        winner: str | None = world.winner
    elif blue_alive and not red_alive:
        winner = "BLUE"
    elif red_alive and not blue_alive:
        winner = "RED"
    else:
        blue, red = world.score("BLUE"), world.score("RED")
        winner = "BLUE" if blue > red else ("RED" if red > blue else None)
    return {
        "seed": seed,
        "ended": world.phase == "ENDED",
        "ticks": world.tick,
        "winner": winner,
        "blue_alive": blue_alive,
        "red_alive": red_alive,
        "score": [world.score("BLUE"), world.score("RED")],
        "wall_seconds": round(elapsed, 2),
        "profile": world.balance.name,
    }


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 27_000
    seeds = list(range(7, 7 + n))
    started = time.perf_counter()
    with ProcessPoolExecutor(max_workers=4) as ex:
        details = list(ex.map(run_seed, [(s, limit) for s in seeds]))
    total = time.perf_counter() - started
    blue_wins = sum(1 for d in details if d["winner"] == "BLUE")
    red_wins = sum(1 for d in details if d["winner"] == "RED")
    draws = sum(1 for d in details if d["winner"] is None)
    win_rate = (blue_wins + 0.5 * draws) / n
    report = {
        "gate": "P1-8",
        "profile": details[0]["profile"],
        "n": n,
        "seed_range": [seeds[0], seeds[-1]],
        "tick_limit": limit,
        "blue_wins": blue_wins,
        "red_wins": red_wins,
        "draws": draws,
        "blue_win_rate": round(win_rate, 3),
        "in_20_80_band": 0.20 <= win_rate <= 0.80,
        "mean_ticks": round(sum(int(d["ticks"]) for d in details) / n),
        "mean_blue_alive": round(sum(int(d["blue_alive"]) for d in details) / n, 2),
        "mean_red_alive": round(sum(int(d["red_alive"]) for d in details) / n, 2),
        "total_wall_seconds": round(total, 1),
        "details": details,
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "details"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
