"""단위: 틱 클록 — 실시간 페이싱·배속·가속·뒤처짐 재동기화."""

from __future__ import annotations

import pytest

from commandgrid.harness.clock import TickClock


class FakeTime:
    """벽시계 대역. `sleep`이 시간을 실제로 밀어 준다."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _clock(speed: float = 1.0, tick_ms: int = 100) -> tuple[TickClock, FakeTime]:
    fake = FakeTime()
    return (
        TickClock(tick_ms=tick_ms, speed=speed, monotonic=fake.monotonic, sleep=fake.sleep),
        fake,
    )


def test_interval_scales_with_speed() -> None:
    clock, _ = _clock(speed=1.0)
    assert clock.interval_s() == pytest.approx(0.1)
    clock.set_speed(2.0)
    assert clock.interval_s() == pytest.approx(0.05)
    clock.set_speed(8.0)
    assert clock.interval_s() == pytest.approx(0.0125)
    clock.set_speed(0.0)
    assert clock.interval_s() == 0.0


def test_wait_next_sleeps_about_one_tick() -> None:
    clock, fake = _clock()
    clock.start()
    for _ in range(3):
        clock.wait_next()
    assert len(fake.sleeps) == 3
    assert sum(fake.sleeps) == pytest.approx(0.3)
    assert fake.now == pytest.approx(0.3)


def test_accelerated_mode_never_sleeps() -> None:
    clock, fake = _clock(speed=0.0)
    clock.start()
    for _ in range(5):
        clock.wait_next()
    assert fake.sleeps == []


def test_falling_behind_resyncs_instead_of_burning_debt() -> None:
    clock, fake = _clock()
    clock.start()
    fake.now = 5.0  # 4틱(0.4초)보다 훨씬 뒤처졌다
    clock.wait_next()
    assert fake.sleeps == []  # 따라잡으려고 몰아 자기지 않는다
    clock.wait_next()
    assert fake.sleeps == [pytest.approx(0.1)]


def test_invalid_speed_and_tick_ms_rejected() -> None:
    with pytest.raises(ValueError):
        TickClock(tick_ms=0)
    clock, _ = _clock()
    with pytest.raises(ValueError):
        clock.set_speed(-1.0)
    with pytest.raises(ValueError):
        clock.set_speed(9.0)
