"""Feature builder (safe version): ask for a feature in plain words.

Lola writes a spec and a proposed recipe in a restricted read-only DSL. It
runs as previews until it earns trust (successful previews + owner
approval). Nothing is ever deployed; external sends are only drafts.
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import get_db
from app.auth.rbac import get_current_user
from app.feature_builder.dsl import RecipeError
from app.feature_builder.service import FeatureBuilder, RecipeNotFound, TrustNotEarned
from app.safety.kill_switch import AutomationPausedError

log = logging.getLogger(__name__)
router = APIRouter()
_LEADERS = ("owner", "manager")


class FeatureRequest(BaseModel):
    request: str = Field(min_length=5, max_length=1000)


class RecipeEdit(BaseModel):
    recipe: dict


class Approval(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)


def _leader(user: dict) -> dict:
    if user.get("role") not in _LEADERS:
        raise HTTPException(status_code=403, detail="Only the owner or a manager can build automations")
    return user


def _fb(user: dict, db) -> FeatureBuilder:
    return FeatureBuilder(db, user["company_id"])


def _handle(fn):
    try:
        return fn()
    except RecipeNotFound:
        raise HTTPException(status_code=404, detail="Recipe not found")
    except (RecipeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except TrustNotEarned as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@router.post("/requests")
async def request_feature(req: FeatureRequest, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _leader(user)
    return _handle(lambda: _fb(user, db).request_feature(req.request, user["sub"]))


@router.get("/recipes")
async def list_recipes(user: dict = Depends(get_current_user), db=Depends(get_db)):
    _leader(user)
    return {"recipes": _fb(user, db).list()}


@router.get("/recipes/{recipe_id}")
async def get_recipe(recipe_id: str, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _leader(user)
    fb = _fb(user, db)
    row = _handle(lambda: fb.get(recipe_id))
    progress = fb.trust_progress(row) if row.get("recipe") else None
    return {"recipe": row, "progress": progress}


@router.put("/recipes/{recipe_id}")
async def edit_recipe(recipe_id: str, req: RecipeEdit, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _leader(user)
    return _handle(lambda: _fb(user, db).update_recipe(recipe_id, req.recipe, user["sub"]))


@router.post("/recipes/{recipe_id}/preview")
async def preview_recipe(recipe_id: str, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _leader(user)
    return _handle(lambda: _fb(user, db).preview(recipe_id, user["sub"]))


@router.post("/recipes/{recipe_id}/approve")
async def approve_recipe(recipe_id: str, req: Approval, user: dict = Depends(get_current_user), db=Depends(get_db)):
    if user.get("role") != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can approve an automation")
    return _handle(lambda: _fb(user, db).approve(recipe_id, user["sub"], "owner", req.reason))


@router.post("/recipes/{recipe_id}/retire")
async def retire_recipe(recipe_id: str, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _leader(user)
    return _handle(lambda: _fb(user, db).retire(recipe_id, user["sub"], user["role"]))


@router.post("/recipes/{recipe_id}/run")
async def run_recipe(recipe_id: str, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _leader(user)
    try:
        return await _fb(user, db).run(recipe_id, user["sub"])
    except AutomationPausedError:
        raise HTTPException(status_code=423, detail="Automation is paused for your company")
    except RecipeNotFound:
        raise HTTPException(status_code=404, detail="Recipe not found")
    except TrustNotEarned as exc:
        raise HTTPException(status_code=403, detail=str(exc))
