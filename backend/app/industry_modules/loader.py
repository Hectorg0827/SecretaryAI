"""
IndustryModuleLoader — loads and caches the active industry module.

Usage:
    module = get_module("wholesale_distribution")
    # or, from company config:
    module = get_module_for_company(company_config)

Adding a new industry:
    1. Create app/industry_modules/<slug>/__init__.py with a class that subclasses IndustryModule
    2. Register it in _REGISTRY below
    3. Done — no other core code changes needed
"""
from __future__ import annotations

import importlib
import logging
from functools import lru_cache
from typing import Optional

from app.industry_modules.base import IndustryModule

log = logging.getLogger(__name__)


# ─── Registry ─────────────────────────────────────────────────────────────────
# Maps slug → fully-qualified class path
# Add new industries here.

_REGISTRY: dict[str, str] = {
    "wholesale_distribution": "app.industry_modules.wholesale_distribution.WholesaleDistributionModule",
    "food_import":            "app.industry_modules.food_import.FoodImportModule",
    # Future modules — add new industries here:
    # "auto_parts":         "app.industry_modules.auto_parts.AutoPartsModule",
    # "building_materials": "app.industry_modules.building_materials.BuildingMaterialsModule",
}

DEFAULT_MODULE = "wholesale_distribution"


# ─── Loader ───────────────────────────────────────────────────────────────────

@lru_cache(maxsize=32)
def get_module(slug: str) -> IndustryModule:
    """
    Load and return a cached IndustryModule instance by slug.
    Raises ValueError if the slug is not registered.
    Raises ImportError if the module class cannot be loaded.
    """
    class_path = _REGISTRY.get(slug)
    if not class_path:
        available = ", ".join(_REGISTRY.keys())
        raise ValueError(
            f"Unknown industry module '{slug}'. Available: {available}"
        )

    module_path, class_name = class_path.rsplit(".", 1)
    mod = importlib.import_module(module_path)
    cls = getattr(mod, class_name)
    return cls()


def is_registered(slug: object) -> bool:
    """True when ``slug`` names a registered industry module."""
    return isinstance(slug, str) and slug in _REGISTRY


def get_module_for_company(company_config: dict) -> IndustryModule:
    """
    Load the industry module configured for a specific company
    (``companies.industry_module``, set from Settings by the owner).
    Falls back to the default module if none is set, or if the stored
    value no longer names a registered module, so Lola keeps working.
    """
    slug = (company_config or {}).get("industry_module") or DEFAULT_MODULE
    if not is_registered(slug):
        log.warning("Company industry module is not registered; using %s", DEFAULT_MODULE)
        slug = DEFAULT_MODULE
    return get_module(slug)


def list_available_modules() -> list[dict]:
    """Return metadata for all registered industry modules."""
    modules = []
    for slug in _REGISTRY:
        try:
            mod = get_module(slug)
            profile = mod.get_profile()
            modules.append({
                "slug": slug,
                "name": profile.name,
                "description": profile.description,
                "business_model": profile.business_model,
            })
        except Exception as exc:
            modules.append({"slug": slug, "error": str(exc)})
    return modules


def clear_cache() -> None:
    """Clear the module cache (useful in tests)."""
    get_module.cache_clear()
