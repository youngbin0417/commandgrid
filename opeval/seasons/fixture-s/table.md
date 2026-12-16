# 작전 평가표 — fixture-s

- 시나리오 `sc-east-coast-01` · 틱 400 · rung [2]
- 진화 시드 [7, 8] · held-out [27, 28]
- 증거 `T0` · `provider_mode = fixture` — **구조 증거다. 모델 성능이 아니다**(I-10).
- 참가자 `blue-anvil` 세대 g001 · `bundle_hash` `45a2cb8f49f3c3d9`

| 참가자 | 종류 | mission_success_rate | n | 95% CI | vs_anchor | vs_field |
|---|---|---|---|---|---|---|
| blue-anvil | bundle | 0.500 | 8 | 0.215~0.785 | +0.00pp | +0.00pp |
| anchor-rulebot-strong | rulebot | 0.500 | 8 | 0.215~0.785 | - | +0.00pp |

## MOE 벡터 (단일 점수로 접지 않는다)

| 참가자 | 목표 달성 | 전력 보존 | 가동률 | 근거 충실도 | 유효율 | 신용(‰) | 비용(µUSD) |
|---|---|---|---|---|---|---|---|
| blue-anvil | 357 | 992 | 1000 | 0‰ | 0.968 | 2.500 | 0 |
| anchor-rulebot-strong | 357 | 992 | 1000 | 0‰ | 0.968 | - | - |

## 게이트

- 승격 가능: **아니오**
- 실패: G-6, G-11
- 해당 없음: G-4, G-7, G-10
