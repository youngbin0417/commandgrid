"""단위: Evals 지표 — Wilson CI, §8.2 추출, 매치업 집계 (SPEC §8.2).

여기서 지키는 것은 두 가지다. 비율에는 항상 `n`이 붙고, 엔진이 측정하지 않는 지표는 0이 아니라
`None`이다(AGENTS §6.3).
"""

from __future__ import annotations

from typing import Any

from commandgrid.evals.metrics import (
    UNMEASURED_NOTES,
    match_row,
    summarize,
    summarize_matchup,
    wilson_interval,
)


def _metrics(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ticks": 500,
        "order_validity": 0.96,
        "orders": {
            "accepted": 48,
            "rejected": 2,
            "dropped_by_adapter": 1,
            "by_reason": {"HUMAN_LOCK": 2},
        },
        "decisions": {"OK": 40, "TIMEOUT": 2},
        "msr_uptime": {"BLUE": 0.9, "RED": 0.8},
        "comms_severing_events": 3,
        "llm": {
            "BLUE": {
                "calls": 10,
                "tokens_in": 10_000,
                "tokens_out": 800,
                "cached_tokens_in": 7_500,
                "cache_hit_ratio": 0.75,
                "latency_ms_avg": 320.0,
                "cost_usd_milli": 12,
                "orders_dropped": 1,
                "retries": 2,
                "decision_latency_ms": {"p50": 300.0, "p95": 900.0, "samples": 10},
            },
            "RED": {
                "calls": 8,
                "tokens_in": 8_000,
                "tokens_out": 640,
                "cached_tokens_in": 0,
                "cache_hit_ratio": 0.0,
                "latency_ms_avg": 280.0,
                "cost_usd_milli": 9,
                "orders_dropped": 0,
                "retries": 0,
                "decision_latency_ms": {"p50": 250.0, "p95": 700.0, "samples": 8},
            },
        },
        "duration_wall_seconds": 1.2,
    }
    base.update(overrides)
    return base


def _order(*, source: str, side: str, tick: int, formation: str, status: str = "ACCEPT") -> dict:
    return {
        "tick": tick,
        "status": status,
        "reason": "ACCEPT" if status == "ACCEPT" else "HUMAN_LOCK",
        "source": source,
        "order": {
            "kind": "hold" if source == "human" else "move",
            "side": side,
            "formation_id": formation,
            "issued_at_tick": tick,
        },
    }


def test_wilson_interval_bounds_and_n() -> None:
    interval = wilson_interval(5.0, 10)
    assert interval.n == 10
    assert 0.15 < interval.low < 0.3
    assert 0.7 < interval.high < 0.85
    assert interval.low < 0.5 < interval.high


def test_wilson_interval_empty_sample_is_wide() -> None:
    interval = wilson_interval(0.0, 0)
    assert (interval.low, interval.high, interval.n) == (0.0, 1.0, 0)


def test_summarize_reports_quartiles_and_total() -> None:
    stat = summarize([1.0, 2.0, 3.0, 4.0])
    assert stat.n == 4
    assert stat.mean == 2.5
    assert stat.min == 1.0
    assert stat.max == 4.0
    assert stat.p50 == 2.5
    assert stat.total == 10.0


def test_summarize_empty_is_none_not_zero() -> None:
    stat = summarize([])
    assert stat.n == 0
    assert stat.mean is None and stat.p95 is None


def test_match_row_extracts_section_8_2_metrics() -> None:
    row = match_row(
        match_id="m-07-a-b",
        matchup="a-vs-b",
        seed=7,
        a_agent="model-a",
        b_agent="rulebot",
        a_side="BLUE",
        result={"winner": "BLUE", "score": {"BLUE": 3, "RED": 1}, "end_reason": "score"},
        metrics=_metrics(),
        orders=(
            _order(source="human", side="BLUE", tick=60, formation="BLU-1"),
            _order(source="agent", side="BLUE", tick=90, formation="BLU-1"),
            _order(source="human", side="BLUE", tick=200, formation="BLU-1", status="REJECT"),
        ),
        llm_sides=frozenset({"BLUE"}),
    )
    assert row.ticks == 500
    assert row.winner_is_a is True
    assert row.winner_agent == "model-a"
    assert row.order_validity == 0.96
    assert row.by_reason == {"HUMAN_LOCK": 2}
    assert row.decision_timeouts == 2
    assert row.msr_uptime == {"BLUE": 0.9, "RED": 0.8}
    assert row.comms_severing_events == 3
    # 미측정은 0이 아니라 None이다.
    assert row.comms_resilience is None
    assert row.friendly_fire_rate is None
    # 룰봇 진영의 계상은 모델 호출이 아니다 → llm에서 빠진다.
    assert set(row.llm) == {"BLUE"}
    assert row.llm["BLUE"].cache_hit_ratio == 0.75
    assert row.llm["BLUE"].decision_latency_ms_p95 == 900.0
    # 비용은 마이크로가 권위 값이고 milli는 표시용 파생이다(SD-7). 구 아티팩트(milli만 있는
    # payload)는 micro로 환산해 읽는다 — 0으로 접히지 않는다.
    assert row.cost_usd_micro == 12_000
    assert row.cost_usd_milli == 12
    # 인간 개입: 2건 접수, 1건 수락, 100틱 안에 같은 제대 지원 1건 → alignment 1.0
    assert row.human.orders == 2
    assert row.human.accepted == 1
    assert row.human.rejected == 1
    assert row.human.override_alignment == 1.0
    assert row.human.support_latency_ticks_p50 == 30.0
    assert row.tactical_efficiency["BLUE"]["score_per_1k_tokens"] == 0.3
    assert row.tactical_efficiency["RED"]["score_per_1k_tokens"] is None


def test_match_row_alignment_ignores_late_support() -> None:
    row = match_row(
        match_id="m-07-a-b",
        matchup="a-vs-b",
        seed=7,
        a_agent="model-a",
        b_agent="rulebot",
        a_side="BLUE",
        result={"winner": None, "score": {"BLUE": 0, "RED": 0}},
        metrics=_metrics(),
        orders=(
            _order(source="human", side="BLUE", tick=60, formation="BLU-1"),
            _order(source="agent", side="BLUE", tick=200, formation="BLU-1"),  # 140틱 뒤
        ),
    )
    assert row.human.override_alignment == 0.0
    assert row.human.support_latency_ticks_p50 is None


def test_summarize_matchup_counts_seats_and_ci() -> None:
    rows = [
        match_row(
            match_id=f"m-{seed:02d}-a-b-{'b' if seat == 'BLUE' else 'r'}",
            matchup="a-vs-b",
            seed=seed,
            a_agent="model-a",
            b_agent="rulebot",
            a_side=seat,
            result={"winner": winner, "score": {"BLUE": 0, "RED": 0}},
            metrics=_metrics(ticks=400 + seed),
            orders=(),
            llm_sides=frozenset({"BLUE"}),
        )
        for seed, seat, winner in [
            (7, "BLUE", "BLUE"),
            (7, "RED", "RED"),
            (8, "BLUE", "RED"),
            (8, "RED", "BLUE"),
        ]
    ]
    summary = summarize_matchup(
        name="a-vs-b", rows=rows, a_agent="model-a", b_agent="rulebot", swap=True
    )
    assert summary.n == 4
    assert summary.seeds == [7, 8]
    assert summary.wins == {"model-a": 2, "rulebot": 2}
    assert (summary.a_wins, summary.b_wins, summary.draws) == (2, 2, 0)
    assert summary.a_win_rate == 0.5
    assert summary.a_win_rate_ci.n == 4
    assert summary.seat_wins == {"BLUE": 2, "RED": 2}
    assert summary.ticks.n == 4
    assert summary.cache_hit_ratio == 0.75  # 가중(캐시/입력 합계)
    assert summary.cost_usd_milli == 12 * 4
    assert summary.self_play is False


def test_summarize_matchup_marks_self_play() -> None:
    row = match_row(
        match_id="m-07-rb-rb-b",
        matchup="rb-vs-rb",
        seed=7,
        a_agent="rulebot",
        b_agent="rulebot",
        a_side="BLUE",
        result={"winner": "RED", "score": {"BLUE": 0, "RED": 0}},
        metrics=_metrics(llm={}),
        orders=(),
    )
    summary = summarize_matchup(name="rb-vs-rb", rows=[row], a_agent="rulebot", b_agent="rulebot")
    assert summary.self_play is True
    assert (summary.a_wins, summary.b_wins) == (0, 1)
    assert summary.seat_wins == {"BLUE": 0, "RED": 1}
    assert summary.wins == {"rulebot": 1}


def test_unmeasured_notes_name_the_two_null_metrics() -> None:
    joined = " ".join(UNMEASURED_NOTES)
    assert "comms_resilience" in joined
    assert "friendly_fire_rate" in joined
