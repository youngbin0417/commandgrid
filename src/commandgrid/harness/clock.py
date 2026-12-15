"""틱 클록 — 실시간(10 Hz)과 가속 페이싱. 벽시계는 하네스에만 있다 (SPEC §3.4).

`speed=1`이면 100 ms/tick(10 Hz)이고, `speed=8`이면 12.5 ms/tick이다.
`speed=0`은 **가속 모드**로, 잠들지 않고 가능한 한 빨리 틱을 돈다(헤드리스 실행·테스트).
엔진은 이 클록을 모른다 — 틱 번호만 안다.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from ..core.ids import TICK_MS

MAX_SPEED: float = 8.0
#: 이만큼(틱 4개분) 뒤처지면 빚을 버리고 지금부터 다시 센다. 느린 렌더·GC로 생긴
#: 누적 지연이 영원히 따라붙지 않게 한다.
RESYNC_TICKS: float = 4.0


class TickClock:
    """틱 간격을 벽시계로 맞춘다. 시간원(`monotonic`)과 잠(`sleep`)은 주입 가능하다."""

    def __init__(
        self,
        *,
        tick_ms: int = TICK_MS,
        speed: float = 1.0,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if tick_ms < 1:
            raise ValueError("tick_ms must be >= 1")
        self._tick_ms = tick_ms
        self._monotonic = monotonic
        self._sleep = sleep
        self._speed = 0.0
        self._deadline = 0.0
        self._started = False
        self.set_speed(speed)

    @property
    def tick_ms(self) -> int:
        return self._tick_ms

    @property
    def speed(self) -> float:
        return self._speed

    def set_speed(self, speed: float) -> None:
        """배속 변경. 0은 가속, 0 초과 `MAX_SPEED` 이하는 실시간 배속이다."""
        if speed < 0 or speed > MAX_SPEED:
            raise ValueError(f"speed must be 0 (accelerated) or 0 < speed <= {MAX_SPEED:g}")
        self._speed = speed

    def interval_s(self) -> float:
        """틱 하나의 벽시계 간격(초). 가속 모드는 0."""
        if self._speed == 0:
            return 0.0
        return self._tick_ms / 1000.0 / self._speed

    def start(self) -> None:
        self._deadline = self._monotonic()
        self._started = True

    def wait_next(self) -> None:
        """다음 틱까지 잔다. 뒤처지면 빚을 버리고 다시 맞춘다."""
        interval = self.interval_s()
        if interval <= 0:
            return
        now = self._monotonic()
        if not self._started:
            self._deadline = now
            self._started = True
        self._deadline += interval
        delay = self._deadline - now
        if delay > 0:
            self._sleep(delay)
            return
        if delay < -interval * RESYNC_TICKS:
            self._deadline = now
