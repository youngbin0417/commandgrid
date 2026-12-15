"""시나리오 팩토리 (데이터).

두 시나리오는 **같은 온톨로지 카탈로그**(`commandgrid/data/ontology.json`)를 공유한다. 엔진에
시나리오별 분기는 없다 — 데이터만 다르다(§2.7, §9.4).
"""

from .east_coast import build_beachhead_scenario, build_terrain
from .ontology import DEFAULT_CATALOG, load_catalog, load_catalog_text
from .ridge_defense import build_ridge_defense_scenario, build_ridge_terrain

__all__ = [
    "DEFAULT_CATALOG",
    "build_beachhead_scenario",
    "build_ridge_defense_scenario",
    "build_ridge_terrain",
    "build_terrain",
    "load_catalog",
    "load_catalog_text",
]
