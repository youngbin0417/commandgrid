"""단위: 오퍼레이터 콘솔 블록 — `coa`·`approval`·`moe`와 `fog` 격리 (설계 §4.8, P4-9).

주장은 넷이다.

1. `state` 메시지에 세 블록이 **추가**되고(additive), 콘솔이 없으면 붙지 않는다(기존 경로 보존).
2. `fog` 뷰는 요청 진영의 COA·보류 항·MOE만 싣는다 — 상대 값은 **가려진 것이 아니라 없는** 것이다.
3. MOE는 미측정을 `None`으로 남긴다(가동률 표본이 없으면 준비도·임무 성공이 `None`).
4. 시계열은 결정론적이고 상한(120점)에서 오래된 점을 버린다.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from commandgrid.harness.runner import MatchConfig, MatchRunner
from commandgrid.server import console_api, moe_api
from commandgrid.server.ws import StreamSession, state_message

ZONE = (9, 7)


def _runner(*, ticks: int = 300, approval: bool = True) -> MatchRunner:
    root = Path(tempfile.mkdtemp())
    config = MatchConfig(
        match_id="m-console-unit",
        seed=7,
        time_limit_ticks=1200,
        beachhead_ticks=100,
        record=True,
        speed=0,
        pacing_ms=1,
        approval=(
            {"enabled": True, "policy": "A-2", "restricted_zones": [list(ZONE)]} if approval else {}
        ),
    )
    runner = MatchRunner(config, artifacts_root=root)
    for _ in range(ticks):
        runner.advance()
    return runner


def _tracker(runner: MatchRunner, *, ticks: int) -> moe_api.MoeTracker:
    tracker = moe_api.MoeTracker()
    tracker.prime(runner.world)
    for _ in range(ticks):
        tracker.sample(runner)
    return tracker


def _blocks(runner: MatchRunner, *, side: str = "BLUE", view: str = "spectator") -> dict[str, Any]:
    tracker = moe_api.MoeTracker()
    tracker.prime(runner.world)
    return console_api.console_state(runner, tracker, side=side, view=view)  # type: ignore[arg-type]


# ---------- 1. 상태 메시지에 붙는다 ----------


def test_state_message_carries_the_console_blocks() -> None:
    runner = _runner()
    blocks = _blocks(runner)
    message = state_message(runner.world, console=blocks)
    for key in ("coa", "approval", "moe"):
        assert key in message
    assert message["coa"]["schema"] == "coa-v1"
    assert message["approval"]["schema"] == "approval-v1"
    assert message["moe"]["schema"] == "moe-v1"
    # 기존 키는 그대로다 — 계약은 추가만 한다.
    assert message["type"] == "state"
    assert {"units", "contacts", "objectives", "supply", "human_locks"} <= set(message)


def test_without_a_console_the_message_is_unchanged() -> None:
    runner = _runner(ticks=10)
    message = state_message(runner.world)
    assert "coa" not in message and "approval" not in message and "moe" not in message


def test_stream_session_attaches_blocks_to_every_full_state() -> None:
    runner = _runner(ticks=120)
    session = StreamSession(
        side="BLUE",
        view="fog",
        console=lambda world: console_api.console_state(
            runner, _tracker(runner, ticks=0), side="BLUE", view="fog"
        ),
    )
    first = session.pull(runner.world)
    assert first[0]["type"] == "state"
    assert "approval" in first[0]
    # 종료 상태(스크러빙 기준점)도 같은 블록을 갖는다.
    assert "moe" in session.final(runner.world)


# ---------- 2. fog 격리 ----------


def test_fog_view_hides_the_other_side_entirely() -> None:
    runner = _runner()
    blocks = _blocks(runner, side="BLUE", view="fog")
    assert list(blocks["coa"]["sides"]) == ["BLUE"]
    assert list(blocks["moe"]["sides"]) == ["BLUE"]
    assert {item["side"] for item in blocks["approval"]["queue"]} <= {"BLUE"}
    assert blocks["approval"]["queue"], "A-2 판에는 보류 항이 있어야 한다"
    # 상대 진영 이름이 블록 어디에도 남지 않는다(가린 값이 아니라 없는 값).
    assert "RED" not in repr({key: blocks[key] for key in ("coa", "approval", "moe")})
    # 진영별 요약이지 전역 요약이 아니다 — 전역 카운터·다이제스트는 실리지 않는다.
    assert "summary" not in blocks["approval"]
    assert "digest" not in blocks["approval"]["side_summary"]
    side = blocks["approval"]["side_summary"]
    assert side["side"] == "BLUE"
    assert side["held"] >= 1


def test_spectator_view_sees_both_sides_and_the_audit_digest() -> None:
    runner = _runner()
    blocks = _blocks(runner, view="spectator")
    assert list(blocks["coa"]["sides"]) == ["BLUE", "RED"]
    assert list(blocks["moe"]["sides"]) == ["BLUE", "RED"]
    assert "audit_digest" in blocks["approval"]["summary"]
    assert {item["side"] for item in blocks["approval"]["queue"]} == {"BLUE", "RED"}


def test_fog_series_carries_only_the_requested_side() -> None:
    runner = _runner()
    tracker = _tracker(runner, ticks=250)
    fog = moe_api.moe_block(
        runner.world,
        tracker=tracker,
        coa_rows={"BLUE": runner.coa_rows("BLUE"), "RED": runner.coa_rows("RED")},
        sides=("BLUE",),
    )
    assert fog["series"], "표본이 있어야 한다"
    assert all(set(point) == {"tick", "BLUE"} for point in fog["series"])


# ---------- 3. MOE — 미측정은 None ----------


def test_moe_without_samples_reports_none_not_zero() -> None:
    runner = _runner(ticks=10)
    tracker = moe_api.MoeTracker()  # 표본도 prime도 없다
    block = moe_api.moe_block(
        runner.world, tracker=tracker, coa_rows={"BLUE": (), "RED": ()}, sides=("BLUE",)
    )
    values = block["sides"]["BLUE"]
    assert values["source"]["comms_uptime_milli"] is None
    assert values["readiness"] is None
    assert values["force_preservation"] is None  # 시작 편성을 모른다
    assert values["mission_success"] is None
    # 측정할 수 있는 값은 숫자다 — 전부 None인 것은 아니다.
    assert isinstance(values["objective_attainment"], int)


def test_moe_uses_the_scenario_judge() -> None:
    runner = _runner(ticks=300)
    tracker = _tracker(runner, ticks=300)
    block = moe_api.moe_block(
        runner.world,
        tracker=tracker,
        coa_rows={"BLUE": runner.coa_rows("BLUE")},
        sides=("BLUE",),
    )
    judge = block["judge"]
    assert judge is not None
    assert judge["scenario_id"] == runner.world.scenario_id
    assert judge["success"]["objective_attainment_min"] == 600
    values = block["sides"]["BLUE"]
    expected = (
        values["objective_attainment"] >= 600
        and values["force_preservation"] >= 600
        and values["readiness"] >= 700
    )
    assert values["mission_success"] is expected
    assert values["source"]["weight_sum"] == 7  # sc-east-coast-01의 목표 가중치 합


def test_moe_values_match_the_opeval_formulas() -> None:
    from commandgrid.evals.opeval.moe import force_preservation, objective_attainment

    runner = _runner(ticks=300)
    tracker = _tracker(runner, ticks=300)
    values = moe_api.moe_block(runner.world, tracker=tracker, coa_rows={}, sides=("BLUE",))[
        "sides"
    ]["BLUE"]
    live = sum(unit.strength for unit in runner.world.units if unit.side == "BLUE")
    assert values["objective_attainment"] == objective_attainment(
        runner.world.score("BLUE"), 7, runner.world.tick
    )
    assert values["force_preservation"] == force_preservation(live, tracker.initial("BLUE"))
    assert (
        values["readiness"]
        == (values["source"]["msr_uptime_milli"] + values["source"]["comms_uptime_milli"]) // 2
    )


def test_series_is_bounded_and_deterministic() -> None:
    runner = _runner(ticks=300)
    first = _tracker(runner, ticks=0)
    second = _tracker(runner, ticks=0)
    for _ in range(300):
        first.sample(runner)
        second.sample(runner)
    assert first.series() == second.series()
    assert len(first.series()) <= moe_api.MAX_SERIES_POINTS
    assert [point["tick"] for point in first.series()] == sorted(
        point["tick"] for point in first.series()
    )

    tiny = moe_api.MoeTracker(sample_every_ticks=50, max_points=2)
    walker = _runner(ticks=0)
    tiny.prime(walker.world)
    for _ in range(400):
        walker.advance()
        tiny.sample(walker)
    assert len(tiny.series()) == 2
    # 마지막 점은 최근 50틱 안이다(표본 간격을 지킨다).
    assert 0 <= walker.world.tick - tiny.series()[-1]["tick"] < 50
    # 같은 틱을 여러 번 보면 표본이 늘지 않는다(틱이 곧 시간이다).
    before = len(tiny.series())
    tiny.sample(walker)
    assert len(tiny.series()) == before


# ---------- 4. ⑤ 결정 감사 추적 ----------


def test_decision_rows_leave_credit_unmeasured_until_the_match_ends() -> None:
    partial = _runner(ticks=300)
    live = console_api.decision_rows(partial, side="BLUE", limit=5)
    assert live["rows"], "라우팅 행이 있어야 한다"
    assert all(row["credit_milli"] is None for row in live["rows"])
    assert live["credit_finalized"] is False
    assert all(row["side"] == "BLUE" for row in live["rows"])
    assert any(row["approval_held"] for row in live["rows"])
    assert any(row["approval_required"] for row in live["rows"])

    finished = _runner(ticks=300)
    finished.finish()
    closed = console_api.decision_rows(finished, side="BLUE", limit=5)
    assert closed["credit_finalized"] is True
    assert any(row["credit_milli"] is not None for row in closed["rows"])


def test_decision_rows_respect_the_limit_and_the_side() -> None:
    runner = _runner(ticks=300)
    rows = console_api.decision_rows(runner, limit=3)["rows"]
    assert len(rows) <= 3
    assert {row["side"] for row in rows} <= {"BLUE", "RED"}
    assert console_api.decision_rows(runner, limit=10_000)["limit"] == (
        console_api.DECISION_LIMIT_MAX
    )
