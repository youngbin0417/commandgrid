"""밸런스 계수 — P1-8 게이트(§10 Phase 1, R-1)의 입력.

Phase 0 기준선에서는 룰봇 대결이 **2,961틱에 BLUE 전멸(0 : 14,805)** 로 끝났다.
원인은 (a) 능선 방어자의 엄폐 우위, (b) 계곡 도로로 각개 도착하는 공격군,
(c) 근접 재밍이 통신을 완전히 끊어 부대가 마지막 태스크로 돌진한 것이다.

이 모듈은 그 축을 **한 곳에서 조정 가능한 정수 계수**로 모은다. 계약(스키마·판정·틱 순서)은
그대로이고, 여기 값만 바뀐다. 값 변경은 AGENTS §2 N-17에 따라
별도 커밋 + `BALANCE.md` 기록 대상이다.

모든 계수는 1/1000 천분율이다(1000 = 기준, 그대로).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .ids import Side


class BalanceProfile(BaseModel):
    """한 매치의 밸런스 계수 묶음. `WorldState.balance`로 고정되어 해시에 포함된다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: 직접사격 피해 제수. 클수록 전투가 오래 걸린다(소모전).
    damage_divisor: int = Field(default=1200, ge=100, le=20_000)
    #: 공격 측(assault_side)의 직접사격 배율 — 집중화력·화력조정 우위.
    assault_bonus: int = Field(default=1000, ge=500, le=4000)
    #: 위 배율이 적용되는 진영. 시나리오 데이터가 정한다(공격군).
    assault_side: Side | None = None
    #: 지형 엄폐 계수 배율. 능선 엄폐(500)를 낮추면 방어 우위가 줄어든다.
    cover_scale: int = Field(default=1000, ge=0, le=2000)
    #: 재머 세기 배율 — 통신 두절의 강도를 조절한다.
    jam_scale: int = Field(default=1000, ge=0, le=2000)
    #: 야포 지원사격 피해 배율.
    artillery_scale: int = Field(default=1000, ge=0, le=3000)
    #: 함포 지원 피해 배율(상륙 페이즈, 공격 측 전용 예산).
    naval_scale: int = Field(default=1000, ge=0, le=3000)
    #: 피격 1회당 억제 상승분(직접사격).
    suppression_per_hit: int = Field(default=30, ge=0, le=200)
    #: 피격 1회당 사기 하락분(직접사격).
    morale_loss_per_hit: int = Field(default=10, ge=0, le=100)
    #: 화력에 의한 사기 충격 배율(직접사격·간접사격 공통). 낮추면 부대가 덜 무너진다.
    morale_shock_scale: int = Field(default=1000, ge=0, le=2000)
    #: 탄약 보충 배율(보급 P1: `gain = scale(40, ammo_gain_scale)`). 1000 = 기준.
    ammo_gain_scale: int = Field(default=1000, ge=0, le=3000)

    @property
    def name(self) -> str:
        """리포트·로그에 쓰는 짧은 식별자(계수 조합의 지문)."""
        return (
            f"dmg{self.damage_divisor}-asl{self.assault_bonus}{self.assault_side or ''}"
            f"-cov{self.cover_scale}-jam{self.jam_scale}"
            f"-art{self.artillery_scale}-nav{self.naval_scale}"
            f"-mor{self.morale_shock_scale}-amg{self.ammo_gain_scale}"
        )

    def fire_multiplier(self, side: Side) -> int:
        """직접사격 피해에 곱하는 진영 배율."""
        if self.assault_side is not None and side == self.assault_side:
            return self.assault_bonus
        return 1000


#: 기준선(조정 전) 계수. Phase 0 관측값(2,961틱 전멸)의 재현용.
BASELINE = BalanceProfile()

#: Phase 1 P1-8 게이트 통과 계수. 근거·측정값은 `BALANCE.md`와 `evals/balance.json`.
TUNED = BalanceProfile(
    damage_divisor=150,
    assault_bonus=3100,
    assault_side="BLUE",
    cover_scale=330,
    jam_scale=300,
    artillery_scale=150,
    naval_scale=1000,
    suppression_per_hit=30,
    morale_loss_per_hit=10,
    morale_shock_scale=145,
    ammo_gain_scale=1000,
)


def scale(value: int, factor: int) -> int:
    """천분율 곱셈(정수). `scale(850, 500) == 425`."""
    return value * factor // 1000
