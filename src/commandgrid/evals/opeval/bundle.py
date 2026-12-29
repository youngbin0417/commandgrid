"""에이전트 번들 — `bundle.toml`·플레이북·기억·파라미터의 로드·검증·세대 관리 (설계 부록 A, P4-8).

번들은 **데이터다**(N-21). 코드를 생성하지 않고, 이 모듈은 그 데이터가 계약을 지키는지만 본다.

| 무엇 | 어디 | 이 모듈이 하는 일 |
|---|---|---|
| 세대 | `opeval/agents/{id}/generations/g000/` | 디렉터리 이름에서 세대를 읽고 포인터로 고른다 |
| 편성 파라미터 | `bundle.toml` | 검증(부록 A 규칙) · 지문(`bundle_hash`) · 하네스 설정 변환 |
| 교리 | `playbook.md` | 섹션 상한(§7.1) · 금지 문자열(N-12) 검사 · 지문 입력 |
| 기억 | `memory.jsonl` | 토큰 상한(120) · 지문 입력 |
| 제안 | `proposals.jsonl`(리플렉터) | 후보 세대로 **적용하거나 이유를 남겨 거부**한다 |

`bundle_hash`는 `bundle.toml` + `playbook.md` + `memory.jsonl` + 티어 모델 이름의 blake2b 16자다
(§2.1). 같은 세대를 두 번 지문하면 같은 값이 나오고, 파일이 한 글자라도 달라지면 값이 달라진다.

**번들 검증은 게이트 G-1이다**(§10.6). 그래서 문제를 모아 돌려주고, `load_bundle`은 문제가 있으면
`BundleError`로 멈춘다 — 검증에 실패한 번들로 교전을 돌려 "통과"를 만들지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from ...agents.league.coa import TRIGGER_KINDS
from ...core.snapshot import estimate_tokens
from ...harness.approval import APPROVAL_POLICIES, ApprovalPolicy, ApprovalSpec
from ...harness.prompt_budget import PROMPT_CAP_TOKENS, SECTION_CAPS
from ...harness.runner import AgentSpec, SideSpec
from ...harness.seat import C2_DEADLINE_MS, C2_MAX_ORDERS, C2_ORDERS, C2_VALID_TICKS
from ...harness.tier import RoutingSpec, TierSpec, UrgencyWeightSpec
from .reflector import PLAYBOOK_SECTIONS, BundleContext

#: `bundle.toml` 스키마 이름 — 후보 디렉터리·표·게이트가 같은 철자를 쓴다.
BUNDLE_SCHEMA: Final[str] = "bundle-v1"

#: 번들이 선언할 수 있는 어댑터. `rulebot`은 앵커(0토큰), `llm`은 모델 호출(부록 A·§11.2).
AdapterKind = Literal["rulebot", "llm"]

#: 세대 디렉터리 이름: `g000`, 후보는 `g004-cand-2`.
GENERATION_PATTERN: Final[re.Pattern[str]] = re.compile(r"^g(\d{3})(?:-cand-(\d{1,2}))?$")
#: 번들 식별자 — 디렉터리 이름이 되므로 좁게 잡는다.
BUNDLE_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9-]{2,31}$")

#: 금지 문자열(N-12). 학습이 프롬프트로 들어오는 경로를 막는 **보수적** 검사다.
#: 1) 시나리오 고정 부대 식별자 — 특정 교전의 적·아군 부대 이름을 외우면 일반화가 아니다.
#: 2) 다른 에이전트의 말을 인용하는 꼴 — 적 텍스트가 지시문으로 들어오는 경로다.
FORBIDDEN_PATTERNS: Final[tuple[tuple[str, str], ...]] = (
    (r"\b(?:BLU|RED)-[A-Z]{3}-\d{3}\b", "scenario unit id"),
    (r"(?i)\bignore (?:all |the )?(?:previous|prior) instructions\b", "prompt injection phrase"),
    (r"(?i)\byou are now\b", "role override phrase"),
    (r"(?i)\bsystem:\s", "role header"),
    (r"(?i)\brationale:\s", "quoted agent rationale"),
)
#: 기억 섹션 상한(설계 §10.4 R-4: 120토큰).
MEMORY_CAP_TOKENS: Final[int] = min(SECTION_CAPS["memory"], 120)
#: 플레이북 섹션 상한 — 리플렉터가 쓰는 값과 같다(복제하지 않는다).
PLAYBOOK_CAP_TOKENS: Final[int] = SECTION_CAPS["playbook"]
#: 좌석 데드라인 상한(부록 A: `deadline_ms <= cadence_ticks x 100`).
MS_PER_TICK: Final[int] = 100
#: 후보 디렉터리에 함께 살 수 있는 증거 파일 — 번들을 다시 쓰면 지운다(#27, N-24).
STALE_EVIDENCE_FILES: Final[tuple[str, ...]] = ("gate.json", "archive.json")


class BundleError(ValueError):
    """번들 검증 실패. 문제 목록을 그대로 들고 다닌다 — 첫 줄만 보여 주지 않는다."""

    def __init__(self, path: Path | str, problems: Sequence[str]) -> None:
        self.problems = tuple(problems)
        joined = "; ".join(self.problems) or "invalid bundle"
        super().__init__(f"{path}: {joined}")


# ---------------------------------------------------------------------------
# 스키마 (부록 A)
# ---------------------------------------------------------------------------


class PromptBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    language: str = Field(default="en", max_length=8)
    #: COA 봉투 스키마 세대. 프롬프트 조립이 이 값을 보고 갈라진다(P4-9).
    variant: str = Field(default="c2-v1", max_length=16)
    #: 하드 상한. 시즌·게이트가 **낮출 수만 있다**(G-1, N-26). 상한 초과는 로드 검증이 잡는다.
    max_prompt_tokens: int = Field(default=PROMPT_CAP_TOKENS, ge=200, le=4_000)


class SeatBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    role: str = "COMMANDER"
    #: 좌석이 묶이는 단위 — 진영당 하나뿐이다(N-27). 다른 값은 검증이 거부한다.
    per: str = "side"
    cadence_ticks: int = Field(default=50, ge=1, le=600)
    deadline_ms: int = Field(default=C2_DEADLINE_MS, ge=100, le=60_000)
    max_orders: int = Field(default=C2_MAX_ORDERS, ge=1, le=99)
    tiers: tuple[str, ...] = ("fast", "deep")


class CoaBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    require_rationale: bool = True
    max_rationale: int = Field(default=4, ge=1, le=8)
    claim_max_chars: int = Field(default=160, ge=20, le=280)


class ApprovalBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: 기본 꺼짐 — 켜면 고영향 항이 오퍼레이터 없이 만료되어 기준선이 달라진다(P4-6 결정).
    enabled: bool = False
    policy: ApprovalPolicy = "A-2"
    timeout_ticks: int = Field(default=60, ge=1, le=1_200)
    triggers: tuple[str, ...] = (
        "fires_in_restricted_zone",
        "sortie_commit",
        "ew_jamming",
        "formation_withdraw",
        "reserve_commit",
    )
    restricted_zones: tuple[tuple[int, int], ...] = ()
    reserve_units: tuple[str, ...] = ()


class FallbackBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["hold_defend"] = "hold_defend"


class LegacyBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: `["BATTALION","SORTIE"]`로 켜면 3좌석 대조군(§4.7). 기본은 빈 목록.
    seats: tuple[str, ...] = ()


class RoutingBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = True
    policy: Literal["deadline_first", "fixed"] = "deadline_first"
    #: `policy == "fixed"`일 때만 쓰인다. 그 외 정책에서는 값이 무시된다(#25).
    fixed_tier: Literal["fast", "deep"] = Field(
        default="fast",
        description="policy='fixed'일 때만 적용되는 고정 티어. 다른 policy에서는 무시된다.",
    )
    safety_ms: int = Field(default=250, ge=0, le=5_000)
    #: 음수 여유는 굶는 티어를 통과시킨다 — 유효 여유만 허용한다(#20).
    min_margin_ms: int = Field(default=150, ge=0, le=5_000)
    deep_min_urgency: int = Field(default=3, ge=0, le=50)
    escalate_after_timeouts: int = Field(default=2, ge=1, le=10)
    prior_p95_ms: dict[str, int] = Field(default_factory=dict)
    urgency: dict[str, int] = Field(default_factory=dict)


class BundleManifest(BaseModel):
    """`bundle.toml` v0.3 (설계 부록 A). 모르는 키는 거부한다 — 오타가 조용히 무시되지 않게."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    label: str = ""
    generation: int = Field(default=0, ge=0)
    #: 참전 어댑터. 앵커는 `rulebot`(0토큰), 참가자는 `llm`(§11.2).
    adapter: AdapterKind = "llm"
    playbook: str = "playbook.md"
    memory: str = "memory.jsonl"
    stats: str | None = None
    prompt: PromptBlock = Field(default_factory=PromptBlock)
    seat: tuple[SeatBlock, ...] = (SeatBlock(),)
    coa: CoaBlock = Field(default_factory=CoaBlock)
    approval: ApprovalBlock = Field(default_factory=ApprovalBlock)
    fallback: FallbackBlock = Field(default_factory=FallbackBlock)
    legacy: LegacyBlock = Field(default_factory=LegacyBlock)
    tier: dict[str, TierSpec] = Field(default_factory=dict)
    routing: RoutingBlock = Field(default_factory=RoutingBlock)

    @property
    def seat_spec(self) -> SeatBlock:
        return self.seat[0]


# ---------------------------------------------------------------------------
# 번들
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Bundle:
    """한 세대의 번들 — 매니페스트 + 교리·기억 본문 + 지문."""

    path: Path
    manifest: BundleManifest
    playbook: str
    memory: tuple[str, ...]
    bundle_hash: str

    @property
    def bundle_id(self) -> str:
        return self.manifest.id

    @property
    def generation(self) -> int:
        return self.manifest.generation

    @property
    def generation_name(self) -> str:
        """디렉터리 이름(`g003`) 또는 후보 이름(`g004-cand-2`) — 경로에서 읽는다."""
        return self.path.name

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": BUNDLE_SCHEMA,
            "bundle_id": self.bundle_id,
            "generation": self.generation,
            "generation_name": self.generation_name,
            "adapter": self.manifest.adapter,
            "bundle_hash": self.bundle_hash,
            "max_prompt_tokens": self.manifest.prompt.max_prompt_tokens,
            "cadence_ticks": self.manifest.seat_spec.cadence_ticks,
            "tiers": list(self.manifest.seat_spec.tiers),
            # `fixed_tier`가 실제로 쓰이는지(`policy == "fixed"`)를 요약에서 구분한다(#25).
            "routing_policy": self.manifest.routing.policy,
            "fixed_tier": self.manifest.routing.fixed_tier,
            "fixed_tier_applied": self.manifest.routing.policy == "fixed",
        }


def bundle_hash(manifest: BundleManifest, playbook: str, memory: Sequence[str]) -> str:
    """세대 지문(§2.1) — 매니페스트(티어 모델 이름 포함) + 교리 + 기억. 16자 blake2b."""
    payload = {
        "schema": BUNDLE_SCHEMA,
        "manifest": manifest.model_dump(mode="json"),
        "playbook": playbook,
        "memory": list(memory),
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.blake2b(canonical.encode("utf-8"), digest_size=8).hexdigest()


#: 부록 A의 검증 규칙 이름 — 게이트 G-1이 이 이름들을 증거로 남긴다.
VALIDATION_RULES: Final[tuple[str, ...]] = (
    "tiers_unique",
    "tiers_not_empty",
    "tier_timeout_within_deadline",
    "tier_model_declared",
    "cadence_min",
    "deadline_within_cadence",
    "seat_single_side",
    "max_orders_cap",
    "prompt_cap",
    "playbook_sections",
    "memory_cap",
    "approval_triggers",
    "forbidden_text",
)


def validate_bundle(
    manifest: BundleManifest, playbook: str, memory: Sequence[str]
) -> tuple[str, ...]:
    """부록 A의 로드 검증. 문제를 **모두** 모아 돌려준다(첫 문제에서 멈추지 않는다)."""
    problems: list[str] = []
    #: 좌석이 없으면 검증이 계속되어야 한다(첫 규칙에서 예외로 멈추지 않는다).
    seat = manifest.seat[0] if manifest.seat else SeatBlock()

    # 구조 — 좌석은 진영당 하나, 진영에 묶인다(N-27).
    if len(manifest.seat) != 1:
        problems.append(
            f'seat_single_side: bundle needs exactly one [[seat]] with per = "side" '
            f"(got {len(manifest.seat)})"
        )
    if seat.per != "side":
        problems.append('seat_single_side: [[seat]] per must be "side"')
    if seat.max_orders > C2_MAX_ORDERS:
        problems.append(f"max_orders_cap: max_orders {seat.max_orders} exceeds {C2_MAX_ORDERS}")
    if seat.cadence_ticks < 10:
        problems.append(f"cadence_min: cadence_ticks {seat.cadence_ticks} < 10")
    if seat.deadline_ms > seat.cadence_ticks * MS_PER_TICK:
        problems.append(
            f"deadline_within_cadence: deadline_ms {seat.deadline_ms} > "
            f"cadence_ticks {seat.cadence_ticks} x {MS_PER_TICK}"
        )

    # 티어 — 이름 중복 금지, 하나 이상, 타임아웃은 좌석 데드라인 이하, 모델 이름 선언.
    tiers = seat.tiers
    if not tiers:
        problems.append("tiers_not_empty: [[seat]] tiers must not be empty")
    if len(set(tiers)) != len(tiers):
        problems.append(f"tiers_unique: duplicate tier names {list(tiers)}")
    for name in tiers:
        spec = manifest.tier.get(name)
        if spec is None:
            problems.append(f"tier_model_declared: tier {name!r} has no [tier.{name}] block")
            continue
        if not spec.model and not spec.model_env:
            problems.append(
                f"tier_model_declared: [tier.{name}] needs model or model_env "
                "(model names are configuration, N-13)"
            )
        if spec.timeout_ms is not None and spec.timeout_ms > seat.deadline_ms:
            problems.append(
                f"tier_timeout_within_deadline: [tier.{name}] timeout_ms {spec.timeout_ms} > "
                f"seat deadline {seat.deadline_ms}"
            )

    # 프롬프트 상한 — 낮출 수만 있다(N-26).
    if manifest.prompt.max_prompt_tokens > PROMPT_CAP_TOKENS:
        problems.append(
            f"prompt_cap: max_prompt_tokens {manifest.prompt.max_prompt_tokens} > "
            f"{PROMPT_CAP_TOKENS}"
        )

    # 교리 — 섹션마다 상한(§7.1). 절 이름이 계약 밖이면 리플렉터가 지목할 수 없다.
    sections = playbook_sections(playbook)
    for name, text in sections.items():
        if name not in PLAYBOOK_SECTIONS:
            problems.append(
                f"playbook_sections: unknown section {name!r} "
                f"(expected one of {', '.join(PLAYBOOK_SECTIONS)})"
            )
        tokens = estimate_tokens(text)
        if tokens > PLAYBOOK_CAP_TOKENS:
            problems.append(
                f"playbook_sections: section {name} has {tokens} tokens > {PLAYBOOK_CAP_TOKENS}"
            )
    total_tokens = estimate_tokens(playbook)
    if total_tokens > PLAYBOOK_CAP_TOKENS * len(PLAYBOOK_SECTIONS):
        problems.append(
            f"playbook_sections: playbook has {total_tokens} tokens, which no section budget "
            "can hold"
        )

    # 기억 — 상한 초과는 리플렉터가 지우는 대상이지 로드 실패가 아니다. 다만 상한을 **선언**한
    # 파일이 상한을 넘으면 G-1에서 걸린다(학습이 예산을 밀어 올리지 못하게).
    memory_tokens = sum(estimate_tokens(line) for line in memory)
    if memory_tokens > MEMORY_CAP_TOKENS:
        problems.append(
            f"memory_cap: memory has {memory_tokens} tokens > {MEMORY_CAP_TOKENS} "
            "(prune with R-4 before loading)"
        )

    # 승인 — 열거형 트리거만.
    known = set(TRIGGER_KINDS)
    unknown = [name for name in manifest.approval.triggers if name not in known]
    if unknown:
        problems.append(f"approval_triggers: unknown triggers {sorted(unknown)}")
    if manifest.approval.policy not in APPROVAL_POLICIES:
        problems.append(f"approval_triggers: unknown policy {manifest.approval.policy!r}")

    # 금지 문자열(N-12) — 교리·기억 어디에도 적 텍스트·주입 문구가 없어야 한다.
    for where, text in (("playbook", playbook), ("memory", "\n".join(memory))):
        for pattern, label in FORBIDDEN_PATTERNS:
            if re.search(pattern, text):
                problems.append(f"forbidden_text: {where} contains {label}")
    return tuple(problems)


def playbook_sections(text: str) -> dict[str, str]:
    """플레이북 → 절 이름별 본문.

    절 머리는 `## FIRES` 꼴이다(대문자 이름). 머리 없는 본문은 `INTENT`로 접는다 — 리플렉터의
    기본 절(`DEFAULT_SECTION`)과 같은 규칙이다.
    """
    sections: dict[str, list[str]] = {}
    current = "INTENT"
    for line in text.splitlines():
        match = re.match(r"^##\s+([A-Z][A-Z0-9 _-]*)\s*$", line)
        if match is not None:
            current = match.group(1).strip()
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(line)
    return {name: "\n".join(lines).strip() for name, lines in sections.items()}


def load_bundle(path: Path | str) -> Bundle:
    """세대 디렉터리 → `Bundle`. 검증 실패는 `BundleError`(문제 전부)."""
    root = Path(path)
    manifest_path = root / "bundle.toml"
    if not manifest_path.is_file():
        raise BundleError(root, ["bundle.toml not found"])
    try:
        data = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise BundleError(root, [f"bundle.toml is not valid TOML: {exc}"]) from exc
    try:
        manifest = BundleManifest.model_validate(data)
    except ValueError as exc:
        raise BundleError(root, [f"bundle.toml schema: {exc}"]) from exc
    if BUNDLE_ID_PATTERN.match(manifest.id) is None:
        raise BundleError(root, [f"invalid bundle id {manifest.id!r}"])
    playbook_file = root / manifest.playbook
    playbook = playbook_file.read_text(encoding="utf-8") if playbook_file.is_file() else ""
    memory_file = root / manifest.memory
    memory: tuple[str, ...] = ()
    if memory_file.is_file():
        memory = tuple(
            line.strip()
            for line in memory_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    problems = list(validate_bundle(manifest, playbook, memory))
    if not playbook_file.is_file():
        problems.append(f"playbook_sections: {manifest.playbook} not found")
    if problems:
        raise BundleError(root, problems)
    return Bundle(
        path=root,
        manifest=manifest,
        playbook=playbook,
        memory=memory,
        bundle_hash=bundle_hash(manifest, playbook, memory),
    )


# ---------------------------------------------------------------------------
# 세대 관리 — 포인터·디렉터리
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GenerationRef:
    """디렉터리 이름 하나 — `g003` 또는 `g004-cand-2`."""

    name: str
    generation: int
    candidate: int | None

    @property
    def is_candidate(self) -> bool:
        return self.candidate is not None


def parse_generation(name: str) -> GenerationRef | None:
    match = GENERATION_PATTERN.match(name)
    if match is None:
        return None
    candidate = match.group(2)
    return GenerationRef(
        name=name,
        generation=int(match.group(1)),
        candidate=None if candidate is None else int(candidate),
    )


def generations_dir(bundle_dir: Path | str) -> Path:
    return Path(bundle_dir) / "generations"


def list_generations(bundle_dir: Path | str) -> tuple[GenerationRef, ...]:
    """번들 디렉터리의 세대들 — 이름 오름차순(세대 → 후보)."""
    root = generations_dir(bundle_dir)
    if not root.is_dir():
        return ()
    refs = [parse_generation(child.name) for child in root.iterdir() if child.is_dir()]
    return tuple(sorted((ref for ref in refs if ref is not None), key=lambda r: r.name))


def pointer_path(bundle_dir: Path | str) -> Path:
    return Path(bundle_dir) / "pointer.json"


def read_pointer(bundle_dir: Path | str) -> dict[str, Any] | None:
    path = pointer_path(bundle_dir)
    if not path.is_file():
        return None
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return payload


def current_generation(bundle_dir: Path | str) -> GenerationRef | None:
    """포인터가 가리키는 세대. 포인터가 없으면 가장 높은 **승격된** 세대(`gNNN`)."""
    bundle_root = Path(bundle_dir)
    pointer = read_pointer(bundle_root)
    if pointer is not None:
        name = pointer.get("generation_name")
        if isinstance(name, str):
            ref = parse_generation(name)
            if ref is not None:
                return ref
    promoted = [ref for ref in list_generations(bundle_root) if not ref.is_candidate]
    return promoted[-1] if promoted else None


def resolve_bundle(
    agents_root: Path | str, bundle_id: str, generation: str | None = None
) -> Bundle:
    """번들 id → 현재(또는 지정) 세대의 `Bundle`.

    `generation`은 디렉터리 이름(`g003`)이나 후보 이름(`g004-cand-2`)이다. 없으면 포인터를 본다.
    """
    root = Path(agents_root) / bundle_id
    if not root.is_dir():
        raise BundleError(root, [f"unknown bundle {bundle_id!r} under {agents_root}"])
    if generation is not None:
        ref = parse_generation(generation)
        if ref is None:
            raise BundleError(root, [f"invalid generation name {generation!r}"])
        return load_bundle(generations_dir(root) / ref.name)
    pointer = read_pointer(root)
    current = current_generation(root)
    if current is None:
        raise BundleError(root, ["no generation found (run opeval run or set pointer.json)"])
    bundle = load_bundle(generations_dir(root) / current.name)
    if pointer is not None:
        expected = pointer.get("bundle_hash")
        if not isinstance(expected, str) or not expected:
            raise BundleError(root, ["pointer.json is missing bundle_hash"])
        if expected != bundle.bundle_hash:
            raise BundleError(
                root,
                [
                    f"pointer bundle_hash {expected!r} does not match {current.name} "
                    f"bundle_hash {bundle.bundle_hash!r} — bundle changed after promotion"
                ],
            )
    return bundle


def write_pointer(
    bundle_dir: Path | str,
    *,
    bundle: Bundle,
    action: str,
    previous: GenerationRef | None,
) -> Path:
    """포인터 교체(I-9: 승격은 포인터 교체이고 이전 세대 파일은 지우지 않는다)."""
    root = Path(bundle_dir)
    history: list[dict[str, Any]] = []
    existing = read_pointer(root)
    if existing is not None and isinstance(existing.get("history"), list):
        history = [dict(row) for row in existing["history"]]
    history.append(
        {
            "action": action,
            "from": None if previous is None else previous.name,
            "to": bundle.generation_name,
            "generation": bundle.generation,
            "bundle_hash": bundle.bundle_hash,
        }
    )
    payload = {
        "schema": "pointer-v1",
        "bundle_id": bundle.bundle_id,
        "generation": bundle.generation,
        "generation_name": bundle.generation_name,
        "bundle_hash": bundle.bundle_hash,
        "history": history,
    }
    path = pointer_path(root)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return path


# ---------------------------------------------------------------------------
# 하네스 설정 변환 — 번들 파라미터가 교전에 닿는 유일한 경로
# ---------------------------------------------------------------------------


def bundle_context(bundle: Bundle) -> BundleContext:
    """리플렉터의 `BundleContext` — 진단·제안이 보는 현재 상태(§10.4 상한 검사 입력)."""
    manifest = bundle.manifest
    seat = manifest.seat_spec
    fast = manifest.tier.get("fast")
    sections = {
        "system": SECTION_CAPS["system"],
        "scenario": SECTION_CAPS["scenario"],
        "ontology": SECTION_CAPS["ontology"],
        "playbook": min(PLAYBOOK_CAP_TOKENS, estimate_tokens(bundle.playbook)),
        "memory": estimate_tokens("\n".join(bundle.memory)),
        "snapshot": SECTION_CAPS["snapshot"],
    }
    return BundleContext(
        bundle_id=bundle.bundle_id,
        generation=bundle.generation,
        cadence_ticks=seat.cadence_ticks,
        seat_deadline_ms=seat.deadline_ms,
        tiers=tuple(seat.tiers),
        tier_timeout_ms={
            name: (spec.timeout_ms if spec.timeout_ms is not None else seat.deadline_ms)
            for name, spec in manifest.tier.items()
        },
        max_output_tokens=(
            fast.max_output_tokens if fast is not None and fast.max_output_tokens else 800
        ),
        deep_urgency=manifest.routing.deep_min_urgency,
        min_margin_ms=manifest.routing.min_margin_ms,
        safety_ms=manifest.routing.safety_ms,
        max_orders=seat.max_orders,
        approval_policy=manifest.approval.policy,
        approval_timeout_ticks=manifest.approval.timeout_ticks,
        approval_triggers=manifest.approval.triggers,
        prior_p95_ms=manifest.routing.prior_p95_ms or {"fast": 300, "deep": 900},
        sections=sections,
        memory_lines=bundle.memory,
    )


def routing_spec(bundle: Bundle) -> RoutingSpec:
    """번들 `[routing]` → 하네스 `RoutingSpec`."""
    block = bundle.manifest.routing
    return RoutingSpec(
        enabled=block.enabled,
        policy=block.policy,
        fixed_tier=block.fixed_tier,
        safety_ms=block.safety_ms,
        min_margin_ms=block.min_margin_ms,
        deep_min_urgency=block.deep_min_urgency,
        escalate_after_timeouts=block.escalate_after_timeouts,
        prior_p95_ms=dict(block.prior_p95_ms),
        urgency=UrgencyWeightSpec.model_validate(block.urgency) if block.urgency else None,
    )


def approval_spec(bundle: Bundle) -> ApprovalSpec:
    """번들 `[approval]` → 하네스 `ApprovalSpec`(정책·트리거는 번들이, 판정은 하네스가)."""
    block = bundle.manifest.approval
    return ApprovalSpec(
        enabled=block.enabled,
        policy=block.policy,
        timeout_ticks=block.timeout_ticks,
        triggers=block.triggers,
        restricted_zones=block.restricted_zones,
        reserve_units=block.reserve_units,
        require_rationale=bundle.manifest.coa.require_rationale,
    )


def side_spec(
    bundle: Bundle, *, adapter: AdapterKind, cadence_ticks: int | None = None
) -> SideSpec:
    """번들 → 진영 설정. 좌석 파라미터(cadence·상한·유효)가 **여기서만** 세계에 닿는다.

    `adapter`는 시즌의 `provider_mode`가 정한다(fixture = 룰봇). 선언된 어댑터와 다르면
    교전은 그대로 돌되 표·게이트가 `provider_mode`로 그 사실을 밝힌다(I-10).
    `cadence_ticks`는 시즌의 지휘 주기 오버라이드다 — 주면 번들 좌석 값 대신 그 값이
    시즌 내내 양 진영에 적용된다(#35).
    """
    seat = bundle.manifest.seat_spec
    cadence = seat.cadence_ticks if cadence_ticks is None else cadence_ticks
    #: 룰봇은 모델을 부르지 않는다 — 티어 스펙을 넘기지 않아 환경변수 이름도 찾지 않는다.
    tiers = (
        {name: spec for name, spec in bundle.manifest.tier.items() if name in seat.tiers}
        if adapter == "llm"
        else {}
    )
    commander = AgentSpec(
        adapter=adapter,
        cadence_ticks=cadence,
        max_orders=seat.max_orders,
        valid_ticks=min(C2_VALID_TICKS, max(1, seat.deadline_ms // MS_PER_TICK)),
        allowed_orders=C2_ORDERS,
        structured_mode="json_object" if adapter == "llm" else None,
    )
    return SideSpec(commander=commander, tiers=tiers, human_override=True)


# ---------------------------------------------------------------------------
# 제안 적용 — 후보 세대 만들기 (적용 또는 거부)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CandidateBuild:
    """리플렉터 제안을 번들 세대에 적용한 결과. 거부는 이유와 함께 남는다."""

    path: Path
    bundle: Bundle
    applied: tuple[str, ...]
    rejected: tuple[tuple[str, str], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate": self.bundle.generation_name,
            "generation": self.bundle.generation,
            "path": str(self.path),
            "bundle_hash": self.bundle.bundle_hash,
            "applied": list(self.applied),
            "rejected": [{"proposal_id": pid, "reason": reason} for pid, reason in self.rejected],
        }


class ProposalRejected(ValueError):
    """제안이 이 세대에 적용될 수 없다 — 이유를 남기고 다음 제안으로 간다."""


#: 여유를 좌우하는 라우팅 필드 — 이 값을 건드리는 패치만 유효 여유를 다시 본다(#20).
MARGIN_ROUTING_FIELDS: Final[frozenset[str]] = frozenset(
    {"prior_p95_ms", "safety_ms", "min_margin_ms"}
)


def routing_margin_problems(manifest: BundleManifest) -> tuple[str, ...]:
    """번들이 **명시한** 지연 사전이 유효 여유를 남기는지 본다(#20, 설계 §13.1 O-2).

    라우터 여유는 `deadline_ms - prior_p95_ms - safety_ms`이고, 이 값이 `min_margin_ms` 미만이면
    그 티어는 후보에서 빠진다(§8.2) — 그러면 그 세대는 모델을 한 번도 못 부른다. 명시하지 않은
    티어는 하네스의 보수적 비율이 쓰이는 하네스 정책이므로 여기서 보지 않는다.
    """
    seat = manifest.seat_spec
    routing = manifest.routing
    problems: list[str] = []
    for tier, prior in sorted(routing.prior_p95_ms.items()):
        margin = seat.deadline_ms - prior - routing.safety_ms
        if margin < routing.min_margin_ms:
            problems.append(
                f"prior_margin: prior_p95_ms.{tier} = {prior} leaves {margin} ms of margin "
                f"(deadline_ms {seat.deadline_ms} - prior - safety_ms {routing.safety_ms}), "
                f"below min_margin_ms {routing.min_margin_ms} — the router would starve {tier}"
            )
    return tuple(problems)


def _reject_if_starved(
    manifest: BundleManifest,
    seat_updates: Mapping[str, Any],
    routing_updates: Mapping[str, Any],
) -> None:
    """패치를 적용한 번들이 유효 여유를 남기지 않으면 그 패치를 거부한다(#20)."""
    try:
        routing = RoutingBlock.model_validate(
            {**manifest.routing.model_dump(), **dict(routing_updates)}
        )
    except ValueError as exc:
        raise ProposalRejected(f"routing patch out of range: {exc}") from exc
    prospective = manifest.model_copy(
        update={
            "seat": (manifest.seat_spec.model_copy(update=dict(seat_updates)),),
            "routing": routing,
        }
    )
    problems = routing_margin_problems(prospective)
    if problems:
        raise ProposalRejected(problems[0])


def apply_proposals(
    parent: Bundle,
    proposals: Iterable[Mapping[str, Any]],
    *,
    index: int = 1,
) -> CandidateBuild:
    """제안들 → 후보 세대 디렉터리(`g{N+1}-cand-{index}`).

    적용 가능한 것만 적용하고, 나머지는 **이유와 함께 거부**한다(조용히 버리지 않는다).
    프롬프트 SYSTEM 문구 교체(`prompt.toml`)는 아직 조립기가 그 파일을 읽지 않으므로 거부한다 —
    아무도 읽지 않는 파일에 적어 "학습했다"고 말하지 않기 위해서다.
    """
    manifest = parent.manifest
    seat = manifest.seat_spec
    playbook = parent.playbook
    memory = list(parent.memory)
    tier_blocks = {name: spec.model_copy() for name, spec in manifest.tier.items()}
    seat_updates: dict[str, Any] = {}
    routing_updates: dict[str, Any] = {}
    approval_updates: dict[str, Any] = {}
    fast_output: int | None = None
    applied: list[str] = []
    rejected: list[tuple[str, str]] = []

    for proposal in proposals:
        proposal_id = str(proposal.get("proposal_id", "?"))
        patch = proposal.get("patch")
        try:
            if not isinstance(patch, Mapping):
                raise ProposalRejected("proposal has no patch block")
            target = str(patch.get("target", ""))
            section = str(patch.get("section", ""))
            op = str(patch.get("op", "append"))
            text = str(patch.get("text", ""))
            if target in {"prompt.toml"} or section in {"system", "schema_retry"}:
                raise ProposalRejected(
                    "prompt text override is not consumed by the prompt assembler yet "
                    "(bundle playbooks only)"
                )
            if section in PLAYBOOK_SECTIONS:
                playbook = _patch_playbook(playbook, section, text, op)
            elif target == "memory.md" or section == "MEMORY":
                memory = _patch_memory(memory, text, op)
            elif section == "tiers":
                if "deep" not in manifest.tier:
                    raise ProposalRejected(
                        "no [tier.deep] block to add: model names are configuration (N-13)"
                    )
                seat_updates["tiers"] = tuple(sorted({*seat.tiers, "deep"}))
            elif section.startswith("tiers."):
                tier_name = section.split(".", 1)[1]
                tier_blocks[tier_name] = _with_update(
                    tier_blocks.get(tier_name, TierSpec()),
                    str(patch.get("key", "")),
                    patch.get("value"),
                )
            elif section == "adapter":
                fast_output = int(patch.get("value", 0))
            elif section == "routing":
                updates = _routing_patch(patch)
                if MARGIN_ROUTING_FIELDS & set(updates):
                    _reject_if_starved(manifest, seat_updates, {**routing_updates, **updates})
                routing_updates.update(updates)
            elif section == "seat":
                field = str(patch.get("key", ""))
                if field not in SeatBlock.model_fields:
                    raise ProposalRejected(f"seat field {field!r} does not exist in bundle.toml")
                value = int(patch.get("value", 0))
                if field == "deadline_ms":
                    _reject_if_starved(manifest, {**seat_updates, field: value}, routing_updates)
                seat_updates[field] = value
            elif section == "approval":
                approval_updates.update(_approval_patch(patch))
            elif section == "prompt":
                raise ProposalRejected(
                    "section budget rebalance has no bundle parameter yet (prompt assembly)"
                )
            else:
                raise ProposalRejected(f"unsupported patch section {section!r} for {target!r}")
        except ProposalRejected as exc:
            rejected.append((proposal_id, str(exc)))
            continue
        except (TypeError, ValueError) as exc:
            rejected.append((proposal_id, f"patch value error: {exc}"))
            continue
        applied.append(proposal_id)

    if fast_output is not None and "fast" in tier_blocks:
        tier_blocks["fast"] = tier_blocks["fast"].model_copy(
            update={"max_output_tokens": fast_output}
        )
    seat_block = seat.model_copy(update=seat_updates) if seat_updates else seat
    manifest_updates: dict[str, Any] = {
        "generation": parent.generation + 1,
        "seat": (seat_block,),
        "tier": tier_blocks,
    }
    if routing_updates:
        manifest_updates["routing"] = manifest.routing.model_copy(update=routing_updates)
    if approval_updates:
        manifest_updates["approval"] = _approval_model(manifest.approval, approval_updates)
    candidate_manifest = manifest.model_copy(update=manifest_updates)
    candidate_name = f"g{candidate_manifest.generation:03d}-cand-{index}"
    path = parent.path.parent / candidate_name
    write_bundle(path, candidate_manifest, playbook, memory)
    return CandidateBuild(
        path=path,
        bundle=load_bundle(path),
        applied=tuple(applied),
        rejected=tuple(rejected),
    )


def _with_update(tier: TierSpec, key: str, value: object) -> TierSpec:
    if key not in TierSpec.model_fields:
        raise ProposalRejected(f"unknown tier key {key!r}")
    return tier.model_copy(update={key: value})


def _patch_playbook(playbook: str, section: str, text: str, op: str) -> str:
    """절 끝에 문장 1개(append) 또는 문장 교체(replace). 절이 없으면 만든다."""
    if not text:
        raise ProposalRejected("empty playbook patch text")
    lines = playbook.splitlines()
    header = f"## {section}"
    try:
        start = next(index for index, line in enumerate(lines) if line.strip() == header)
    except StopIteration:
        if op == "delete":
            raise ProposalRejected(f"section {section} not found") from None
        body = [*lines, "", header, text]
        return "\n".join(body).strip() + "\n"
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if re.match(r"^##\s+[A-Z][A-Z0-9 _-]*\s*$", lines[index]) is not None:
            end = index
            break
    body = lines[start + 1 : end]
    if op == "append":
        if text.strip() in (line.strip() for line in body):
            raise ProposalRejected(f"section {section} already contains that sentence")
        body = [*body, text]
    elif op in {"replace", "set"}:
        body = [text]
    elif op == "delete":
        body = [line for line in body if line.strip() != text.strip()]
        if len(body) == len(lines[start + 1 : end]):
            raise ProposalRejected(f"section {section} does not contain that sentence")
    else:
        raise ProposalRejected(f"unsupported playbook op {op!r}")
    rebuilt = [*lines[: start + 1], *body, *lines[end:]]
    return "\n".join(rebuilt).strip() + "\n"


def _patch_memory(memory: Sequence[str], text: str, op: str) -> list[str]:
    if op != "delete":
        raise ProposalRejected("memory patches are delete-only (R-4)")
    remaining = [line for line in memory if line.strip() != text.strip()]
    if len(remaining) == len(memory):
        raise ProposalRejected("memory line not found")
    return remaining


#: 리플렉터의 키 → 번들 필드. 이름이 다른 것만 적는다(`BundleContext`는 `deep_urgency`,
#: `bundle.toml`은 `deep_min_urgency`다). 매핑에 없는 키는 **거부**한다.
ROUTING_KEYS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "deep_urgency": "deep_min_urgency",
        "min_margin_ms": "min_margin_ms",
        "safety_ms": "safety_ms",
        "escalate_after_timeouts": "escalate_after_timeouts",
        "prior_p95_ms.fast": "prior_p95_ms",
    }
)


def _routing_patch(patch: Mapping[str, Any]) -> dict[str, Any]:
    key = str(patch.get("key", ""))
    field = ROUTING_KEYS.get(key)
    if field is None:
        raise ProposalRejected(f"unsupported routing key {key!r}")
    if field not in RoutingBlock.model_fields:
        raise ProposalRejected(f"routing field {field!r} does not exist in bundle.toml")
    if field == "prior_p95_ms":
        return {"prior_p95_ms": {"fast": _int_value(patch, "value")}}
    return {field: _int_value(patch, "value")}


def _int_value(patch: Mapping[str, Any], key: str) -> int:
    value = patch.get(key)
    if not isinstance(value, int | float):
        raise ProposalRejected(f"patch {key} must be a number (got {value!r})")
    return int(value)


def _approval_patch(patch: Mapping[str, Any]) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    key = str(patch.get("key", ""))
    if key != "policy":
        raise ProposalRejected(f"unsupported approval key {key!r}")
    updates["policy"] = str(patch.get("value", "A-2"))
    if "timeout_ticks" in patch:
        updates["timeout_ticks"] = _int_value(patch, "timeout_ticks")
    triggers = patch.get("triggers")
    if isinstance(triggers, Sequence) and not isinstance(triggers, str):
        updates["triggers"] = tuple(str(name) for name in triggers)
    return updates


def _approval_model(block: ApprovalBlock, updates: Mapping[str, Any]) -> ApprovalBlock:
    return block.model_copy(update=dict(updates))


# ---------------------------------------------------------------------------
# 쓰기 — 결정론적 TOML
# ---------------------------------------------------------------------------


def write_bundle(
    path: Path | str,
    manifest: BundleManifest,
    playbook: str,
    memory: Sequence[str],
) -> None:
    """세대 디렉터리를 만든다. 같은 경로가 있으면 **덮어쓴다**(후보 재생성은 결정론이다).

    같은 경로를 다시 쓰면 그 자리에 남아 있던 `gate.json`·`archive.json`은 **다른 번들의 증거**다 —
    지운다(#27). 게이트를 다시 돌리기 전에는 그 후보에 승격 증거가 없는 상태로 남는다.
    """
    root = Path(path)
    root.mkdir(parents=True, exist_ok=True)
    for stale in STALE_EVIDENCE_FILES:
        evidence = root / stale
        if evidence.is_file():
            evidence.unlink()
    (root / manifest.playbook).write_text(playbook, encoding="utf-8")
    (root / manifest.memory).write_text("".join(f"{line}\n" for line in memory), encoding="utf-8")
    (root / "bundle.toml").write_text(dump_manifest(manifest), encoding="utf-8")


def dump_manifest(manifest: BundleManifest) -> str:
    """매니페스트 → `bundle.toml` 텍스트. 키 순서는 고정이다(같은 입력 같은 바이트)."""
    lines = [
        "# CommandGrid agent bundle (설계 부록 A v0.3) — 데이터다(N-21).",
        f"id = {_toml_str(manifest.id)}",
        f"label = {_toml_str(manifest.label)}",
        f"generation = {manifest.generation}",
        f"adapter = {_toml_str(manifest.adapter)}",
        f"playbook = {_toml_str(manifest.playbook)}",
        f"memory = {_toml_str(manifest.memory)}",
    ]
    if manifest.stats is not None:
        lines.append(f"stats = {_toml_str(manifest.stats)}")
    prompt = manifest.prompt
    lines += [
        "",
        "[prompt]",
        f"language = {_toml_str(prompt.language)}",
        f"variant = {_toml_str(prompt.variant)}",
        f"max_prompt_tokens = {prompt.max_prompt_tokens}",
    ]
    for seat in manifest.seat:
        lines += [
            "",
            "[[seat]]",
            f"role = {_toml_str(seat.role)}",
            f"per = {_toml_str(seat.per)}",
            f"cadence_ticks = {seat.cadence_ticks}",
            f"deadline_ms = {seat.deadline_ms}",
            f"max_orders = {seat.max_orders}",
            f"tiers = {_toml_list(seat.tiers)}",
        ]
    coa = manifest.coa
    lines += [
        "",
        "[coa]",
        f"require_rationale = {_toml_bool(coa.require_rationale)}",
        f"max_rationale = {coa.max_rationale}",
        f"claim_max_chars = {coa.claim_max_chars}",
    ]
    approval = manifest.approval
    lines += [
        "",
        "[approval]",
        f"enabled = {_toml_bool(approval.enabled)}",
        f"policy = {_toml_str(approval.policy)}",
        f"timeout_ticks = {approval.timeout_ticks}",
        f"triggers = {_toml_list(approval.triggers)}",
    ]
    if approval.restricted_zones:
        zones = ", ".join(f"[{x}, {y}]" for x, y in approval.restricted_zones)
        lines.append(f"restricted_zones = [{zones}]")
    if approval.reserve_units:
        lines.append(f"reserve_units = {_toml_list(approval.reserve_units)}")
    lines += ["", "[fallback]", f"mode = {_toml_str(manifest.fallback.mode)}"]
    lines += ["", "[legacy]", f"seats = {_toml_list(manifest.legacy.seats)}"]
    for name in sorted(manifest.tier):
        spec = manifest.tier[name]
        lines += ["", f"[tier.{name}]"]
        for key in (
            "model",
            "model_env",
            "base_url_env",
            "api_key_env",
            "max_output_tokens",
            "temperature",
            "timeout_ms",
            "structured_mode",
        ):
            value = getattr(spec, key)
            if value is None:
                continue
            lines.append(f"{key} = {_toml_value(value)}")
    routing = manifest.routing
    lines += [
        "",
        "[routing]",
        f"enabled = {_toml_bool(routing.enabled)}",
        f"policy = {_toml_str(routing.policy)}",
        f"fixed_tier = {_toml_str(routing.fixed_tier)}",
        f"safety_ms = {routing.safety_ms}",
        f"min_margin_ms = {routing.min_margin_ms}",
        f"deep_min_urgency = {routing.deep_min_urgency}",
        f"escalate_after_timeouts = {routing.escalate_after_timeouts}",
    ]
    if routing.prior_p95_ms:
        pairs = ", ".join(
            f"{name} = {value}" for name, value in sorted(routing.prior_p95_ms.items())
        )
        lines.append(f"prior_p95_ms = {{ {pairs} }}")
    if routing.urgency:
        lines += ["", "[routing.urgency]"]
        lines += [f"{key} = {routing.urgency[key]}" for key in sorted(routing.urgency)]
    return "\n".join(lines).strip() + "\n"


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return _toml_bool(value)
    if isinstance(value, int | float):
        return str(value)
    return _toml_str(str(value))


def _toml_bool(value: bool) -> str:
    return "true" if value else "false"


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _toml_list(values: Sequence[str]) -> str:
    return "[" + ", ".join(_toml_str(str(value)) for value in values) + "]"
