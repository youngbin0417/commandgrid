# 시즌 `s-2026-12-a` — 첫 시즌 계획 + 실측(`[T2]`) 1회전

같은 시나리오·같은 앵커·같은 프롬프트 상한을 두 실행 모드로 돈다.

| 파일 | 무엇 | 증거 등급 |
|---|---|---|
| `season.toml` | **계획** — `provider_mode = "fixture"`. 룰봇으로 도는 구조 증거(모델을 부르지 않는다, I-10) | `[T0]` |
| `season.real.toml` | **실측** — `provider_mode = "real"`. 실제 모델 호출, 600틱(60초)·`n = 1`·상한 `$3.00`·단가표 `[budget]` | `[T2]` |

## 실측 산출물 (`season.real.toml` 실행 뒤)

`cg opeval gate`가 같은 디렉터리에 쓰기 때문에, 기준선(g000) 산출물은 `.g000.`을 붙여 따로 보존한다.
게이트 재실행이 같은 `match_id`로 `runs/`를 덮어쓰는 문제(설계 §13.1 O-4) 때문에 표·시즌 요약을
파일로 남겨 두는 것이다.

| 경로 | 무엇 |
|---|---|
| `season.g000.json` · `table.g000.json` · `table.g000.md` · `moe.g000.json` | 시즌 1회전(**g000**, 후보 없음) — 4교전·지출 43,896 µUSD·임무 성공 0.25 vs 앵커 0.50 |
| `season.json` · `table.json` · `table.md` · `moe.json` | 마지막으로 돌린 시즌 — 여기서는 후보 `g001-cand-2` |
| `generations/g000/` | 리플렉터 진단 — `proposals.jsonl`(3건)·`reflections.json`(교전별 분류·제안) |
| `generations/g001-cand-2/gate.json`·`archive.json` | 게이트 G-1~G-11 판정과 아카이브 한 줄 |
| `opeval/agents/blue-anvil/generations/g001-cand-2/` | 후보 세대 본문(플레이북 2문장 + `prior_p95_ms.fast`) |

수치·한계·설계로 돌려보낸 것: `SPEC.md` §12.12, `docs/design/self-evolving-agent-league.md` §13.1.

## 실행

```bash
set -a && . ./.env && set +a
export CG_ALLOW_REAL=1 CG_MAX_USD=3.00
export CG_LLM_MODEL=<모델> CG_BLUE_FAST_LLM_MODEL=<모델> CG_BLUE_DEEP_LLM_MODEL=<모델>
export CG_LLM_EXTRA_BODY='{"<추론 필드>": {"type": "disabled"}}'
uv run cg opeval run      --season opeval/seasons/s-2026-12-a/season.real.toml
uv run cg opeval diagnose --season opeval/seasons/s-2026-12-a/season.real.toml --bundle blue-anvil --apply 1
uv run cg opeval gate     --season opeval/seasons/s-2026-12-a/season.real.toml \
  --bundle blue-anvil --candidate g001-cand-2 --baseline-cost-micro 10974
```

600틱 교전 하나가 60초(틱당 100 ms)다. 사다리를 계약(`[5, 15]`)으로 올리면 20교전 ≈ 20분,
60교전 ≈ 60분이 걸린다 — 한 프로세스가 5분을 넘지 못하는 환경에서는 `n = 1`이 상한이고, 그래서
G-6(표본)이 실패한다.
