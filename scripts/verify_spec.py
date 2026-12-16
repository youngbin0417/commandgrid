"""SPEC.md 코드 블록을 추출해 문법·import·스모크 체크를 다시 돌린다.

사용:
    cd projects/commandgrid
    uv run python scripts/verify_spec.py

검사:
1. SPEC.md의 모든 ```python 블록이 `# file: src/commandgrid/...` 헤더를 갖는가
   (헤더 없는 블록은 계약 코드가 아닌 예시/설정으로 AST 파싱만 한다)
2. AST 파싱이 되는가 (문법 오류 0)
3. 추출한 모듈이 `src/commandgrid`의 실행 코드와 같은가 (문서-코드 드리프트)
4. 추출한 패키지만으로 스모크 테스트가 통과하는가

Phase 0에서는 design/contract 사본과 비교했지만, Phase 1-A에서 계약 코드가
`src/commandgrid`로 승격됨에 따라 이제 src와 비교한다.

Phase 1-B-1에서 `harness/`·`server/`·`cli.py`(런타임 계층)가 추가되면서 "문서 모듈 집합 ==
src 모듈 집합"이라는 등식은 성립하지 않게 됐다. SPEC은 제품·프로토콜 **계약**(도메인 모델,
틱 규칙, 어댑터 경계)의 실행 사본이고, 런타임 계층은 SPEC §7.6의 서술 계약과 테스트로
검증한다. 그래서 규칙을 다음처럼 나눈다.

- 계약 계층(`core/`·`scenarios/`·`agents/`): **모든** 모듈이 SPEC 코드 블록으로 문서화되어야 하고,
  문서 코드는 src와 바이트 단위로 같아야 한다.
- 런타임 계층(`harness/`·`server/`·`cli.py`): `RUNTIME_MODULES`에 **명시적으로 등재**되어야 한다.
  목록에 없는 새 모듈이 생기면 실패한다(문서 없는 코드가 조용히 늘지 않게).
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "SPEC.md"
SRC = ROOT / "src" / "commandgrid"
SMOKE = ROOT / "design" / "contract" / "smoke_test.py"
BUILD = ROOT / ".verify"
FENCE = re.compile(r"```python\n(.*?)```", re.DOTALL)
HEADER = re.compile(r"# file: (src/commandgrid/[a-z_/]+\.py)")

#: 계약 계층 — SPEC 코드 블록이 반드시 있어야 한다.
CONTRACT_PREFIXES = ("commandgrid/core/", "commandgrid/scenarios/", "commandgrid/agents/")
#: 설계 문서의 §11.1 시즌 예시 — 선언된 `[season]` 키가 실제로 읽히는지 대조한다(§5 권위).
DESIGN = ROOT / "docs" / "design" / "self-evolving-agent-league.md"
SEASON_EXAMPLE = re.compile(r"### 11\.1 시즌\s*\n\s*```toml\n(.*?)```", re.DOTALL)
#: 런타임 계층 — SPEC 코드 블록 대신 §7.6 서술 계약 + 테스트로 검증한다.
RUNTIME_MODULES = frozenset(
    {
        "commandgrid/cli.py",
        "commandgrid/harness/artifacts.py",
        "commandgrid/harness/approval.py",
        "commandgrid/harness/budget.py",
        "commandgrid/harness/clock.py",
        "commandgrid/harness/credit.py",
        "commandgrid/harness/replay.py",
        "commandgrid/harness/router.py",
        "commandgrid/harness/routing.py",
        "commandgrid/harness/prompt_budget.py",
        "commandgrid/harness/runner.py",
        "commandgrid/harness/scheduler.py",
        "commandgrid/harness/seat.py",
        "commandgrid/harness/fallback.py",
        "commandgrid/harness/tier.py",
        "commandgrid/harness/verify.py",
        "commandgrid/evals/matrix.py",
        "commandgrid/evals/gate.py",
        "commandgrid/evals/metrics.py",
        "commandgrid/evals/pilot.py",
        "commandgrid/evals/report.py",
        "commandgrid/evals/runner.py",
        "commandgrid/evals/opeval/reflector.py",
        "commandgrid/evals/opeval/bundle.py",
        "commandgrid/evals/opeval/moe.py",
        "commandgrid/evals/opeval/season.py",
        "commandgrid/evals/opeval/table.py",
        "commandgrid/evals/opeval/gate.py",
        "commandgrid/evals/opeval/archive.py",
        "commandgrid/evals/opeval/evolver.py",
        "commandgrid/evals/opeval/projection.py",
        "commandgrid/server/app.py",
        "commandgrid/server/console_api.py",
        "commandgrid/server/human_api.py",
        "commandgrid/server/map_api.py",
        "commandgrid/server/moe_api.py",
        "commandgrid/server/replay_api.py",
        "commandgrid/server/replay_app.py",
        "commandgrid/server/static.py",
        "commandgrid/server/ws.py",
    }
)


def fail(message: str) -> None:
    print(f"FAIL {message}")
    raise SystemExit(1)


def verify_season_keys() -> None:
    """설계 §11.1에 선언된 시즌 키가 `SeasonSpec`에 실제로 읽히고 강제되는지 대조한다(#35, §5)."""
    import tomllib
    from dataclasses import fields

    from commandgrid.evals.opeval.season import SeasonSpec

    match = SEASON_EXAMPLE.search(DESIGN.read_text(encoding="utf-8"))
    if match is None:
        fail("season example (### 11.1 시즌 toml block) not found in design doc")
    example = tomllib.loads(match.group(1))
    declared = sorted(example.get("season", {}))
    known = {item.name for item in fields(SeasonSpec)}
    unknown = [key for key in declared if key not in known]
    if unknown:
        fail(f"season keys declared in design §11.1 are not read by SeasonSpec: {unknown}")
    season_files = sorted((ROOT / "opeval" / "seasons").glob("*/*.toml"))
    if not season_files:
        fail("no season files under opeval/seasons to check")
    for path in season_files:
        try:
            spec = SeasonSpec.from_toml(path)
        except ValueError as exc:
            fail(f"{path.relative_to(ROOT)} rejected by SeasonSpec: {exc}")
            continue
        raw = tomllib.loads(path.read_text(encoding="utf-8"))["season"]
        for key in ("cadence_ticks", "pacing_ms"):
            if key in raw and spec.as_dict()[key] != raw[key]:
                fail(f"{path.relative_to(ROOT)}: {key} not carried into SeasonSpec")
    print(
        f"OK   season keys authority checked ({len(declared)} declared, "
        f"{len(season_files)} season files loaded)"
    )


def main() -> int:
    verify_season_keys()
    text = SPEC.read_text()
    blocks = FENCE.findall(text)
    if not blocks:
        fail("no python code blocks found in SPEC.md")

    if BUILD.exists():
        shutil.rmtree(BUILD)
    (BUILD / "commandgrid").mkdir(parents=True)
    # 패키지 `__init__.py`는 SPEC 코드 블록이 아니라 배관이다 — 실제 패키지에서 그대로 복사한다.
    # (하드코딩하면 `commandgrid.agents`처럼 재수출하는 패키지가 추출본에서 비어 버린다.)
    for init in sorted(SRC.rglob("__init__.py")):
        target = BUILD / "commandgrid" / init.relative_to(SRC)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(init.read_text())

    extracted: dict[str, str] = {}
    headerless = 0
    for index, block in enumerate(blocks, start=1):
        lines = block.splitlines()
        if not lines:
            continue
        match = HEADER.search("\n".join(lines[:2]))
        if match is None:
            # 코드 블록이 python이지만 파일 헤더가 없으면 계약 코드가 아니다 (예시/설정)
            try:
                ast.parse(block)
            except SyntaxError as exc:
                fail(f"block #{index} syntax error: {exc}")
            headerless += 1
            continue
        rel = match.group(1)
        body = "\n".join(lines[1:]).rstrip("\n") + "\n"
        try:
            ast.parse(body)
        except SyntaxError as exc:
            fail(f"{rel} syntax error: {exc}")
        target = BUILD / "commandgrid" / Path(rel).relative_to("src/commandgrid")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)
        extracted[rel] = body

    # 패키지 데이터(`commandgrid/data/*.json`)도 계약의 일부다 — 온톨로지 카탈로그처럼 코드가 아닌
    # 파일로 들어가는 데이터는 추출한 패키지에도 같이 넣어야 스모크 테스트가 읽을 수 있다.
    data_src = SRC / "data"
    if data_src.is_dir():
        shutil.copytree(data_src, BUILD / "commandgrid" / "data")

    extracted_rel = {rel.removeprefix("src/") for rel in extracted}
    documented = sorted(extracted_rel)
    actual = sorted(
        f"commandgrid/{p.relative_to(SRC).as_posix()}"
        for p in SRC.rglob("*.py")
        if p.name != "__init__.py"
    )
    undocumented_contract = [
        rel for rel in actual if rel.startswith(CONTRACT_PREFIXES) and rel not in extracted_rel
    ]
    if undocumented_contract:
        fail(f"contract modules missing from SPEC.md: {undocumented_contract}")
    unknown = [rel for rel in actual if rel not in documented and rel not in RUNTIME_MODULES]
    if unknown:
        fail(f"src modules neither documented nor listed as runtime in verify_spec.py: {unknown}")
    duplicated = sorted(RUNTIME_MODULES & set(documented))
    if duplicated:
        fail(f"runtime modules must not be duplicated as SPEC code blocks: {duplicated}")

    for rel, body in extracted.items():
        source = SRC / Path(rel).relative_to("src/commandgrid")
        if source.read_text().rstrip("\n") + "\n" != body:
            fail(f"{rel} differs from src/commandgrid copy")

    print(
        f"OK   {len(extracted)} contract modules parsed, {len(blocks)} blocks checked"
        f" ({headerless} headerless examples)"
    )
    print("OK   doc code == src/commandgrid code (contract layer)")
    print(
        f"OK   runtime layer declared: {len(RUNTIME_MODULES)} modules"
        f" ({len(actual) - len(RUNTIME_MODULES)} contract + {len(RUNTIME_MODULES)} runtime)"
    )

    # 스모크 테스트는 **추출한 패키지**를 import해야 한다. 원본 경로에서 실행하면 `sys.path[0]`이
    # `design/contract`가 되어 옛 Phase 0 사본(design/contract/commandgrid)이 먼저 잡힌다.
    # 그러면 문서-코드 검증이 조용히 무력해진다. 그래서 `.verify/`로 복사해 실행한다.
    runner = BUILD / "smoke_test.py"
    shutil.copyfile(SMOKE, runner)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(BUILD)
    proc = subprocess.run(
        [sys.executable, str(runner)],
        cwd=str(BUILD),
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    tail = proc.stdout.strip().splitlines()[-2:]
    if proc.returncode != 0:
        print(proc.stdout[-3000:])
        print(proc.stderr[-3000:])
        fail("smoke test against doc-extracted package failed")
    for line in tail:
        print(f"OK   {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
