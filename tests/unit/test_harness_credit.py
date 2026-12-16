"""단위: 결정 단위 신용 — 창 산식·분할·무명령·절단·워밍업·승패 역전 (설계 §9, F-5, SD-5).

이 파일의 중심 주장은 하나다: **신용은 승패와 분리돼 있다.** 패배한 판에도 좋은 결정은 양수이고,
승리한 판에도 나쁜 결정은 음수다(브리프의 "승패 역전 분리"). 그래서 같은 국지 델타에 승자만
뒤집은 두 장부가 **같은 행**을 내는 것을 직접 확인한다.
"""

from __future__ import annotations

from commandgrid.core.ids import Side
from commandgrid.core.world import ContactRecord, WorldState
from commandgrid.harness import credit
from commandgrid.harness.credit import (
    WARMUP_TICKS,
    WINDOW_LONG_TICKS,
    WINDOW_SHORT_TICKS,
    CreditBook,
    DecisionInput,
    percentile_int,
    score_window,
    side_view,
)
from commandgrid.scenarios import build_beachhead_scenario


def _first_of(world: WorldState, side: Side) -> str:
    return world.units_of(side)[0].unit_id


def _tuned(
    tick: int,
    *,
    winner: Side | None = None,
    blue_loss: int = 0,
    red_killed: bool = False,
    blue_linked_lost: int = 0,
    objective: Side | None = None,
    interdiction: int = 0,
    observe_red: bool = False,
) -> WorldState:
    """시나리오 하나를 틱·국지 델타만 바꿔 재구성한다. 승자(`winner`)는 신용의 입력이 아니다."""
    world = build_beachhead_scenario(seed=7)
    red_id = _first_of(world, "RED")
    units = []
    severed_left = blue_linked_lost
    for unit in world.units:
        update: dict[str, object] = {}
        if unit.side == "BLUE" and blue_loss:
            update["strength"] = max(0, unit.strength - blue_loss)
        if unit.side == "BLUE" and severed_left > 0 and unit.comms == "LINKED":
            update["comms"] = "SEVERED"
            severed_left -= 1
        if unit.side == "RED" and red_killed and unit.unit_id == red_id:
            update["strength"] = 0
        units.append(unit.model_copy(update=update) if update else unit)
    objectives = world.objectives
    if objective is not None:
        objectives = (
            world.objectives[0].model_copy(update={"holder": objective}),
            *world.objectives[1:],
        )
    supply = world.supply
    if interdiction:
        supply = tuple(
            route.model_copy(
                update={
                    "segments": tuple(
                        segment.model_copy(update={"interdiction": interdiction})
                        for segment in route.segments
                    )
                }
            )
            if route.side == "BLUE"
            else route
            for route in world.supply
        )
    contacts = world.contact_memory
    if observe_red:
        enemy = next(unit for unit in world.units if unit.unit_id == red_id)
        contacts = tuple(
            sorted(
                (
                    *world.contact_memory,
                    ContactRecord(
                        observer_side="BLUE",
                        enemy_unit_id=red_id,
                        kind=enemy.kind,
                        sector=enemy.sector,
                        last_seen_tick=tick,
                    ),
                ),
                key=lambda record: (record.observer_side, record.enemy_unit_id),
            )
        )
    return world.model_copy(
        update={
            "tick": tick,
            "units": tuple(units),
            "objectives": objectives,
            "supply": supply,
            "contact_memory": contacts,
            "winner": winner,
        }
    )


def _decision(
    seq: int,
    tick: int,
    *,
    side: Side = "BLUE",
    issued: int = 5,
    accepted: int = 5,
    status: str = "OK",
) -> DecisionInput:
    return DecisionInput(
        side=side,
        seat_id=f"{side}:TOC-C2",
        role="COMMANDER",
        decision_seq=seq,
        tick=tick,
        status=status,  # type: ignore[arg-type]
        issued=issued,
        accepted=accepted,
        order_ids=tuple(f"ord-{tick:06d}-{index:03d}" for index in range(issued)),
    )


def _book(*frames: WorldState, side: Side = "BLUE") -> CreditBook:
    book = CreditBook("m-s7-credit-unit")
    for frame in frames:
        book.observe(frame)
    return book


def test_good_decision_is_positive_even_when_its_side_lost() -> None:
    """패배한 판(BLUE 패)에서도 국지적으로 좋은 결정 — 적 1개 격추·목표 획득 — 은 양수다."""
    book = _book(
        _tuned(400, winner="RED", objective="RED", observe_red=True),
        _tuned(550, winner="RED", objective="BLUE", observe_red=True, red_killed=True),
        _tuned(700, winner="RED", objective="BLUE", observe_red=True, red_killed=True),
    )
    book.record(_decision(0, 400))
    rows = book.finalize()
    assert len(rows) == 1
    row = rows[0]
    assert row.enemy_units_destroyed_short == 1
    assert row.objective_holder_changes_short > 0
    assert row.credit_milli > 0, row.as_dict()


def test_bad_decision_is_negative_even_when_its_side_won() -> None:
    """승리한 판(BLUE 승)에서도 국지적으로 나쁜 결정 — 손실·목표 상실·명령 거부 — 은 음수다."""
    book = _book(
        _tuned(400, winner="BLUE", objective="BLUE"),
        _tuned(
            550,
            winner="BLUE",
            objective="RED",
            blue_loss=400,
            blue_linked_lost=3,
            interdiction=400,
        ),
        _tuned(
            700,
            winner="BLUE",
            objective="RED",
            blue_loss=400,
            blue_linked_lost=3,
            interdiction=400,
        ),
    )
    book.record(_decision(0, 400, accepted=2))
    row = book.finalize()[0]
    assert row.own_strength_lost_short > 0
    assert row.validity_permille == 400
    assert row.credit_milli < 0, row.as_dict()


def test_outcome_does_not_change_credit() -> None:
    """같은 국지 델타에 **승자만** 뒤집으면 행이 바이트 수준으로 같다.

    신용은 승패의 함수가 아니다 — 이 한 줄이 "승패 역전 분리"의 기계적 증거다.
    """

    def rows(winner: Side) -> list[dict[str, object]]:
        book = _book(
            _tuned(400, winner=winner, objective="RED", observe_red=True),
            _tuned(550, winner=winner, objective="BLUE", observe_red=True, red_killed=True),
            _tuned(700, winner=winner, objective="BLUE", observe_red=True, red_killed=True),
        )
        book.record(_decision(0, 400))
        return [row.as_dict() for row in book.finalize()]

    assert rows("RED") == rows("BLUE")


def test_overlapping_windows_split_the_delta() -> None:
    """같은 진영에서 창이 겹치면 델타를 겹치는 결정 수로 나눈다(§9.3)."""
    frames = (
        _tuned(400, objective="RED", observe_red=True),
        _tuned(550, objective="BLUE", observe_red=True, red_killed=True),
        _tuned(650, objective="BLUE", observe_red=True, red_killed=True),
        _tuned(700, objective="BLUE", observe_red=True, red_killed=True),
    )
    single = _book(*frames)
    single.record(_decision(0, 400))
    single_credit = single.finalize()[0].credit_milli_short

    pair = _book(*frames)
    pair.record(_decision(0, 400))
    pair.record(_decision(1, 500))
    rows = pair.finalize()
    assert [row.share_denominator_short for row in rows] == [2, 2]
    # 같은 델타를 둘이 나누므로 각 몫은 단독보다 작다(반올림은 정수 나눗셈 한 번).
    assert all(row.credit_milli_short < single_credit for row in rows)
    assert sum(row.credit_milli_short for row in rows) >= single_credit // 2


def test_decision_without_orders_earns_nothing() -> None:
    """명령 없는 결정은 남의 성과를 받지 않는다 — 교환·목표·보급·통신·유효성 항이 0이다(§9.3)."""
    book = _book(
        _tuned(400, objective="RED", observe_red=True),
        _tuned(550, objective="BLUE", observe_red=True, red_killed=True),
        _tuned(700, objective="BLUE", observe_red=True, red_killed=True),
    )
    book.record(_decision(0, 400, issued=0, accepted=0))
    row = book.finalize()[0]
    # 원자료 델타는 남지만(무엇이 일어났는지), 점수에는 자기 몫이 없다(§9.3).
    assert row.issued == 0
    assert row.validity_permille == 0
    assert row.credit_milli_short == 0
    assert row.credit_milli == 0


def test_late_decision_carries_only_the_late_term() -> None:
    """타임아웃은 `late` 항(-60)만 받는다 — 그 외 항은 무명령과 같다."""
    book = _book(_tuned(400), _tuned(550), _tuned(700))
    book.record(_decision(0, 400, issued=0, accepted=0, status="TIMEOUT"))
    row = book.finalize()[0]
    assert row.late == 1
    assert row.credit_milli == -60


def test_truncated_window_is_kept_but_excluded_from_aggregate() -> None:
    """교전 종료로 창이 잘리면 `truncated`로 남기고 집계에서 뺀다(§9.3)."""
    book = _book(_tuned(700), _tuned(800))
    book.record(_decision(0, 700))
    row = book.finalize()[0]
    assert row.truncated_long is True
    assert row.window_long == (700, 800)
    summary = book.summary()
    assert summary["samples"] == 0
    assert summary["excluded_truncated"] == 1


def test_warmup_ticks_are_excluded_from_aggregate() -> None:
    """`tick < 300` 결정은 원자료에 남고 집계에서만 빠진다(§9.3)."""
    assert WARMUP_TICKS == 300
    book = _book(_tuned(200), _tuned(350), _tuned(500))
    book.record(_decision(0, 200))
    row = book.finalize()[0]
    assert row.truncated is False
    assert row.eval_eligible is False
    summary = book.summary()
    assert summary["samples"] == 0
    assert summary["excluded_warmup"] == 1
    assert summary["rows"] == {"BLUE": 1, "RED": 0}


def test_row_per_decision_including_skipped() -> None:
    """행 수 == 결정 수 — `SKIPPED`도 행을 남긴다(§9.6)."""
    book = _book(_tuned(400), _tuned(550), _tuned(700), _tuned(1000))
    for seq, tick in enumerate((400, 450, 500)):
        book.record(_decision(seq, tick))
    book.record(_decision(3, 550, issued=0, accepted=0, status="SKIPPED"))
    rows = book.finalize()
    assert [row.decision_seq for row in rows] == [0, 1, 2, 3]
    assert [row.status for row in rows] == ["OK", "OK", "OK", "SKIPPED"]
    assert len(rows) == book.decision_count("BLUE")
    assert book.records("RED") == ()


def test_side_view_does_not_read_enemy_strength_without_contact() -> None:
    """접촉이 없으면 상대 부대는 시야에 없다 — 상대 손실 크기를 신용이 읽지 않는다(§9.5)."""
    world = _tuned(400)
    blind = side_view(world, "BLUE")
    assert blind.known_enemy == ()
    seeing = side_view(_tuned(400, observe_red=True), "BLUE")
    assert len(seeing.known_enemy) == 1
    assert seeing.known_enemy[0][1] == 1000


def test_credit_milli_stays_inside_the_contract_range() -> None:
    """`credit_milli`는 [-1000, 1000]이다(§9.4). 극단 델타에서도 계약을 넘지 않는다."""
    open_view = side_view(_tuned(400, objective="RED"), "BLUE")
    close_view = side_view(
        _tuned(550, objective="BLUE", blue_loss=900, blue_linked_lost=10, interdiction=1000),
        "BLUE",
    )
    score = score_window(open_view, close_view, issued=1, accepted=0, late=1, share=1)
    assert credit.CREDIT_MIN <= score.credit_milli <= credit.CREDIT_MAX
    assert score.validity_milli == -900


def test_window_constants_match_the_design() -> None:
    assert WINDOW_SHORT_TICKS == 150
    assert WINDOW_LONG_TICKS == 300
    assert percentile_int([], 50) == 0
    assert percentile_int([-5, 0, 5], 50) == 0
