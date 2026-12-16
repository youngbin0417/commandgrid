"""매치 아티팩트 — `runs/{match_id}/` 기록 (SPEC §1.4).

레이아웃:

```text
runs/{match_id}/
├── manifest.json          설정·시드·프로토콜·에이전트 식별자·초기 해시·온톨로지 지문
├── ontology.json          그 교전이 쓴 온톨로지 카탈로그 원문(리플레이 자기완결, H-5)
├── replay/
│   ├── events.jsonl       틱별 이벤트
│   ├── orders.jsonl       수락/거부 판정이 붙은 모든 명령
│   ├── locks.jsonl        인간 개입 잠금 전이(리플레이에 필요)
│   └── hashes.json        해시 계약 v2 헤더 + 100틱마다 상태 해시(무결성 체인)
├── credit.BLUE.jsonl      결정 단위 신용(설계 §9) — BLUE 투영만
├── credit.RED.jsonl       결정 단위 신용 — RED 투영만
├── routing.jsonl          결정별 라우팅·프롬프트 예산(설계 §8.6, P4-4)
├── coa.BLUE.jsonl         결정별 COA 전문 — 의도·작전목록·근거·리스크·승인(설계 §4.3, P4-6)
├── coa.RED.jsonl          결정별 COA — RED 투영
├── operator.jsonl         승인·기각·수정·만료·사후 검토·통보 감사(설계 §4.5, P4-6)
├── result.json            승자·점수·소요 틱
├── metrics.json           지표 + 표본 수
└── report.md              사람이 읽는 결과
```

파일 I/O는 하네스에만 있다. `core/`는 이 모듈을 import하지 않는다.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

MATCH_ID_PATTERN = re.compile(r"^m-[a-z0-9-]{3,32}$")
HASH_INTERVAL_TICKS: int = 100

ARTIFACT_NAMES: tuple[str, ...] = (
    "manifest.json",
    "ontology.json",
    "result.json",
    "metrics.json",
    "report.md",
    "credit.BLUE.jsonl",
    "credit.RED.jsonl",
    "routing.jsonl",
    "coa.BLUE.jsonl",
    "coa.RED.jsonl",
    "operator.jsonl",
    "replay/events.jsonl",
    "replay/orders.jsonl",
    "replay/locks.jsonl",
    "replay/hashes.json",
)


class ArtifactStore:
    """매치 하나의 아티팩트 디렉터리를 소유한다. `match_id`는 경로가 되므로 패턴을 강제한다."""

    def __init__(self, root: Path, match_id: str) -> None:
        if MATCH_ID_PATTERN.match(match_id) is None:
            raise ValueError(f"invalid match_id for artifact path: {match_id!r}")
        self._root = Path(root) / match_id
        self._match_id = match_id

    @classmethod
    def from_run_path(cls, path: Path) -> ArtifactStore:
        """`runs/{match_id}` 경로에서 스토어를 복원한다(`cg replay verify`)."""
        run_path = Path(path)
        return cls(run_path.parent, run_path.name)

    @property
    def match_id(self) -> str:
        return self._match_id

    @property
    def root(self) -> Path:
        return self._root

    def create(self) -> None:
        """이 매치 디렉터리를 새로 만든다.

        같은 `match_id`로 다시 돌릴 때 이전 기록을 **대체**한다. JSONL에 덧붙이면 두 판의 명령이
        섞여 리플레이가 깨지기 때문이다(하네스가 소유한 `runs/{match_id}/`만 건드린다).
        """
        if self._root.exists():
            shutil.rmtree(self._root)
        (self._root / "replay").mkdir(parents=True, exist_ok=True)

    def path(self, name: str) -> Path:
        """화이트리스트 안의 아티팩트 경로만 돌려준다(경로 이탈 차단)."""
        if name not in ARTIFACT_NAMES:
            raise KeyError(name)
        return self._root / name

    def exists(self, name: str) -> bool:
        return self.path(name).is_file()

    def listing(self) -> tuple[dict[str, Any], ...]:
        return tuple(
            {
                "name": name,
                "path": str(self.path(name)),
                "bytes": self.path(name).stat().st_size,
            }
            for name in ARTIFACT_NAMES
            if self.path(name).is_file()
        )

    def read_json(self, name: str) -> dict[str, Any]:
        payload: dict[str, Any] = json.loads(self.path(name).read_text(encoding="utf-8"))
        return payload

    def write_manifest(self, payload: Mapping[str, Any]) -> Path:
        return self._write_json("manifest.json", payload)

    def write_result(self, payload: Mapping[str, Any]) -> Path:
        return self._write_json("result.json", payload)

    def write_metrics(self, payload: Mapping[str, Any]) -> Path:
        return self._write_json("metrics.json", payload)

    def write_report(self, text: str) -> Path:
        target = self.path("report.md")
        target.write_text(text, encoding="utf-8")
        return target

    def write_ontology(self, canonical_text: str) -> Path:
        """그 교전이 쓴 온톨로지 카탈로그 **원문**을 남긴다(H-5).

        리플레이는 이 파일로 세계를 재구성하고 `ontology_hash`로 대조한다. 그래서 데이터가
        나중에 바뀌어도 과거 교전이 자기 카탈로그로 재생된다 — 리플레이 계약이 자기완결이 된다.
        """
        target = self.path("ontology.json")
        target.write_text(canonical_text.rstrip("\n") + "\n", encoding="utf-8")
        return target

    def read_ontology_text(self) -> str | None:
        """기록된 카탈로그 원문. 구 아티팩트에는 없다(그때는 `None`)."""
        target = self.path("ontology.json")
        return target.read_text(encoding="utf-8") if target.is_file() else None

    def append_event(self, payload: Mapping[str, Any]) -> None:
        self._append_jsonl("replay/events.jsonl", payload)

    def append_order(self, payload: Mapping[str, Any]) -> None:
        self._append_jsonl("replay/orders.jsonl", payload)

    def append_lock(self, payload: Mapping[str, Any]) -> None:
        self._append_jsonl("replay/locks.jsonl", payload)

    def write_credit(self, side: str, text: str) -> Path:
        """진영별 신용 행 파일(설계 §9.6). `credit.{SIDE}.jsonl` 하나에 결정만 들어간다.

        진영별로 나누는 것이 격리다(§9.5) — 리플렉터는 자기 진영 파일만 읽는다.
        """
        target = self.path(f"credit.{side}.jsonl")
        target.write_text(text, encoding="utf-8")
        return target

    def write_routing(self, text: str) -> Path:
        """결정별 라우팅 행 파일(설계 §8.6). 한 매치의 모든 좌석·진영 행이 순서대로 들어간다."""
        target = self.path("routing.jsonl")
        target.write_text(text, encoding="utf-8")
        return target

    def read_routing(self) -> tuple[dict[str, Any], ...]:
        """라우팅 행. 없으면 빈 튜플(라우팅 이전 아티팩트)."""
        return self._read_jsonl("routing.jsonl")

    def write_coa(self, side: str, text: str) -> Path:
        """진영별 COA 행 파일(설계 §12.1). `coa_id`가 라우팅·신용·감사 행의 조인 키다."""
        target = self.path(f"coa.{side}.jsonl")
        target.write_text(text, encoding="utf-8")
        return target

    def read_coa(self, side: str) -> tuple[dict[str, Any], ...]:
        """COA 행. 없으면 빈 튜플(P4-6 이전 아티팩트)."""
        return self._read_jsonl(f"coa.{side}.jsonl")

    def write_operator(self, text: str) -> Path:
        """오퍼레이터 개입 감사 행(설계 §4.5·§12.1). 매치 종료에 한 번 쓴다."""
        target = self.path("operator.jsonl")
        target.write_text(text, encoding="utf-8")
        return target

    def read_operator(self) -> tuple[dict[str, Any], ...]:
        """감사 행. 없으면 빈 튜플(P4-6 이전 아티팩트)."""
        return self._read_jsonl("operator.jsonl")

    def read_credit(self, side: str) -> str:
        """신용 행 파일 본문. 없으면 빈 문자열(구 아티팩트)."""
        target = self._root / f"credit.{side}.jsonl"
        return target.read_text(encoding="utf-8") if target.is_file() else ""

    def write_hashes(
        self,
        entries: Sequence[tuple[int, str]],
        *,
        final_tick: int,
        final_hash: str,
        hash_contract_version: int,
        ontology_hash: str,
        bake_hash: str,
        bake_version: int,
    ) -> Path:
        """해시 체인 + 계약 메타(H-3). 헤더만 읽어도 어느 온톨로지·어느 bake로 돈 판인지 안다."""
        return self._write_json(
            "replay/hashes.json",
            {
                "hash_contract_version": hash_contract_version,
                "ontology_hash": ontology_hash,
                "bake_hash": bake_hash,
                "bake_version": bake_version,
                "interval_ticks": HASH_INTERVAL_TICKS,
                "entries": [{"tick": tick, "hash": value} for tick, value in entries],
                "final": {"tick": final_tick, "hash": final_hash},
            },
        )

    def read_orders(self) -> tuple[dict[str, Any], ...]:
        return self._read_jsonl("replay/orders.jsonl")

    def read_events(self) -> tuple[dict[str, Any], ...]:
        return self._read_jsonl("replay/events.jsonl")

    def read_locks(self) -> tuple[dict[str, Any], ...]:
        return self._read_jsonl("replay/locks.jsonl")

    def read_hashes(self) -> dict[str, Any]:
        return self.read_json("replay/hashes.json")

    def _write_json(self, name: str, payload: Mapping[str, Any]) -> Path:
        target = self.path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return target

    def _append_jsonl(self, name: str, payload: Mapping[str, Any]) -> None:
        target = self.path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def _read_jsonl(self, name: str) -> tuple[dict[str, Any], ...]:
        target = self.path(name)
        if not target.is_file():
            return ()
        rows: list[dict[str, Any]] = []
        for raw in target.read_text(encoding="utf-8").splitlines():
            if raw.strip():
                row: dict[str, Any] = json.loads(raw)
                rows.append(row)
        return tuple(rows)


def _seat_line(manifest: Mapping[str, Any]) -> str:
    """첫 줄의 좌석 요약. 좌석이 하나면 그 사실 자체가 증거다(N-27)."""
    agents = manifest.get("agents") or []
    mode = manifest.get("seat_mode")
    labels = [
        str(agent.get("seat_id") or f"{agent.get('side')}:{agent.get('role')}")
        for agent in agents
        if isinstance(agent, Mapping)
    ]
    prefix = "" if mode is None else f"모드 `{mode}` · "
    return f"{prefix}{len(labels)}개 ({', '.join(labels) or '없음'})"


def render_report(
    *,
    manifest: Mapping[str, Any],
    result: Mapping[str, Any],
    metrics: Mapping[str, Any],
    scenes: Sequence[Mapping[str, Any]],
) -> str:
    """`report.md` — 주장과 증거를 분리한다(SPEC §8.4). 여기 수치는 모두 T0다."""
    credit = metrics.get("credit") or {}
    credit_by_side: Mapping[str, Any] = credit.get("by_side") or {}
    lines: list[str] = [
        f"# 매치 리포트 — {manifest.get('match_id', '?')}",
        "",
        "## 1. 요약",
        "",
        f"- 시나리오: `{manifest.get('scenario_id', '?')}` · 시드 `{manifest.get('seed', '?')}`",
        f"- 결과: 승자 **{result.get('winner') or '무승부'}**"
        f" · 점수 BLUE {result.get('score', {}).get('BLUE')}"
        f" : RED {result.get('score', {}).get('RED')}",
        f"- 소요: {result.get('ticks')}틱 ({(result.get('ticks') or 0) / 10:.1f}초 시뮬레이션)"
        f" · 벽시계 {result.get('duration_wall_seconds')}초",
        f"- 종료 사유: {result.get('end_reason', '?')}"
        f" · 중단됨: {'예' if result.get('stopped') else '아니오'}",
        f"- 프로토콜: v{manifest.get('protocol_version', '?')}"
        f" · 상태 해시: `{result.get('state_hash', '?')}`",
        f"- 좌석: {_seat_line(manifest)}",
        "",
        "## 2. 지표 (T0 — 구조 증거)",
        "",
        "| 지표 | 값 | 정의 |",
        "|---|---|---|",
        f"| `order_validity` | {metrics.get('order_validity')} | 수락 / 발행 |",
        f"| `msr_uptime` (BLUE) | {metrics.get('msr_uptime', {}).get('BLUE')}"
        " | SEVERED 아닌 틱 비율 |",
        f"| `msr_uptime` (RED) | {metrics.get('msr_uptime', {}).get('RED')}"
        " | SEVERED 아닌 틱 비율 |",
        f"| `human_orders` | {metrics.get('human', {}).get('orders')} | 인간 명령 수 |",
        f"| `decision_timeout` | {metrics.get('decisions', {}).get('timeout', 0)}"
        " | 데드라인 초과로 폐기된 관측 |",
        f"| `credit.mean_milli` (BLUE) | {credit_by_side.get('BLUE')}"
        " | 결정 단위 신용 평균(§9.4, 워밍업·절단 제외) |",
        f"| `credit.mean_milli` (RED) | {credit_by_side.get('RED')}"
        " | 결정 단위 신용 평균(§9.4, 워밍업·절단 제외) |",
        "",
        "명령 판정:",
        "",
        "| 사유 | 건수 |",
        "|---|---|",
    ]
    by_reason: Mapping[str, Any] = metrics.get("orders", {}).get("by_reason", {})
    if by_reason:
        for reason, count in sorted(by_reason.items()):
            lines.append(f"| `{reason}` | {count} |")
    else:
        lines.append("| (거부 없음) | 0 |")
    lines.extend(["", "## 3. 장면", ""])
    if scenes:
        for scene in scenes:
            lines.append(
                f"- 틱 {scene.get('tick')} · `{scene.get('kind')}`"
                f" · {scene.get('summary', '')}".rstrip()
            )
    else:
        lines.append("- 기록된 장면 없음(짧은 매치)")
    lines.extend(
        [
            "",
            "## 4. 한계",
            "",
            "- 이 리포트는 **T0(구조) 증거**다. LLM 성능·승률 주장이 아니다(AGENTS §6.1).",
            "- 룰봇은 기준 구현이며 전술적 우수성을 주장하지 않는다.",
            "- 밸런스 계수는 Phase 1-A 게이트(n=20)에서 확정된 값이며 여기서 바꾸지 않았다.",
            "",
            "## 5. 재현",
            "",
            "```bash",
            f"uv run cg match run --config <설정> --seed {manifest.get('seed', '?')}",
            f"uv run cg replay verify runs/{manifest.get('match_id', '?')}",
            "```",
            "",
            f"- 정적 컨텍스트: `{manifest.get('static_context_id', '?')}`",
            f"- 스케줄러: {manifest.get('scheduler_mode')} · 배속 {manifest.get('speed')}"
            f" · 페이싱 {manifest.get('pacing_ticks_ms')} ms",
            "",
        ]
    )
    return "\n".join(lines)
