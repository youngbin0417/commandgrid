# fixture 시즌의 산출물 — 무엇을 읽어야 하나

이 디렉터리의 JSON/JSONL/MD 파일은 **커밋되는 증거**다(교전 아티팩트 `runs/`는 gitignore).
`provider_mode = "fixture"`(룰봇, 0토큰)이므로 **구조 증거 `[T0]`**이고 모델 성능이 아니다(I-10).

| 파일 | 내용 |
|---|---|
| `season.json` | 시즌 정의·사다리·예산 + 교전 행(재현에 필요한 전부, 벽시계 없음) |
| `table.json`·`table.md` | 평가표 — `mission_success_rate`·CI·`vs_anchor`/`vs_field`·MOE 벡터 |
| `moe.json` | 교전별 MOE 벡터와 참가자/앵커 집계 |
| `generations/g000/proposals.jsonl` | 리플렉터 제안(대표 트레이스 1건) |
| `generations/g000/reflections.json` | 교전별 진단 요약·대표 선택·번들 컨텍스트 |
| `generations/g001-cand-1/gate.json` | 후보의 G-1~G-11 판정(`promotable = false`) |
| `generations/g001-cand-1/archive.json` | 아카이브 기술자(비용 x 임무 성공, 6x6 로그 빈) |

후보 번들 본체는 `opeval/agents/blue-anvil/generations/g001-cand-1/`에 있다.

`gate`는 후보를 시즌에 다시 넣어 돌리므로, 마지막 명령 뒤의 `season.json`·`table.json`·`moe.json`은
**후보(g001)의 교전**이다. 세대 비교가 필요하면 `git show HEAD:opeval/seasons/fixture-s/table.json`처럼
커밋본(=`run` 시점의 g000)과 나란히 보면 된다.

## 재생성

```bash
cd projects/commandgrid
uv run cg opeval run      --season fixture-s
uv run cg opeval diagnose --season fixture-s --bundle blue-anvil --apply 1
uv run cg opeval gate     --season fixture-s --bundle blue-anvil --candidate g001-cand-1
```

같은 명령을 두 번 돌리면 위 파일들이 **바이트로 같다**(`tests/unit/test_opeval_season.py`가 확인한다).
`promote`는 이 후보에서 **거부**된다 — 사다리가 계약(`5→15→20`)보다 짧고(G-6) 룰봇 COA에는 근거가
없다(G-11). fixture가 승격을 만들지 않는다는 것이 이 증거의 요점이다.
