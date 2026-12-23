"""Feature-builder recipes: store, preview, earn trust, approve, run.

Trust ladder (stored in ``automation_recipes.trust_level``):

* ``preview_only`` — new or edited recipe; can only run as a preview.
* ``notify``       — owner approved after ``required_previews`` successful
                      previews of THIS exact recipe (sha256). May run and
                      notify the owner; email outputs are still only drafts.
* ``retired``      — switched off.

Editing a recipe changes its hash, which resets trust to ``preview_only``
(previews of an older version no longer count).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.actions.audit import log_action_sync
from app.feature_builder.dsl import RecipeError, execute_recipe, recipe_sha256, validate_recipe
from app.feature_builder.spec import write_spec

log = logging.getLogger(__name__)

DEFAULT_REQUIRED_PREVIEWS = 3


class RecipeNotFound(LookupError):
    pass


class TrustNotEarned(PermissionError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _one(result) -> dict:
    rows = result.data
    if not isinstance(rows, list):
        raise RuntimeError("unexpected database response")
    if not rows:
        raise RecipeNotFound("Recipe not found")
    return rows[0]


class FeatureBuilder:
    def __init__(self, db: Any, company_id: str):
        self._db = db
        self._company_id = company_id

    # ── Create / read ────────────────────────────────────────────────────────

    def request_feature(self, request_text: str, user_id: str) -> dict:
        drafted = write_spec(request_text)
        recipe = drafted["recipe"]
        row = {
            "company_id": self._company_id,
            "title": (recipe or {}).get("name") or request_text.strip()[:120],
            "request_text": request_text.strip(),
            "spec": drafted["spec"],
            "recipe": recipe,
            "recipe_sha256": recipe_sha256(recipe) if recipe else None,
            "trust_level": "preview_only",
            "required_previews": DEFAULT_REQUIRED_PREVIEWS,
            "created_by": user_id,
        }
        created = _one(self._db.table("automation_recipes").insert(row).execute())
        self._audit(user_id, "feature_recipe_proposed", {"recipe_id": created.get("id")}, None)
        return created

    def get(self, recipe_id: str) -> dict:
        return _one(self._db.table("automation_recipes").select("*")
                    .eq("company_id", self._company_id).eq("id", recipe_id).execute())

    def list(self) -> list[dict]:
        rows = (self._db.table("automation_recipes").select("*")
                .eq("company_id", self._company_id).order("created_at", desc=True)
                .limit(100).execute()).data
        return rows if isinstance(rows, list) else []

    def update_recipe(self, recipe_id: str, recipe: dict, user_id: str) -> dict:
        normalized = validate_recipe(recipe)
        self.get(recipe_id)
        updated = _one(self._db.table("automation_recipes").update({
            "recipe": normalized, "recipe_sha256": recipe_sha256(normalized),
            "title": normalized["name"], "trust_level": "preview_only",
            "approved_by": None, "approved_at": None, "updated_at": _now(),
        }).eq("company_id", self._company_id).eq("id", recipe_id).execute())
        self._audit(user_id, "feature_recipe_edited", {"recipe_id": recipe_id}, None)
        return updated

    # ── Preview ──────────────────────────────────────────────────────────────

    def preview(self, recipe_id: str, user_id: str) -> dict:
        row = self.get(recipe_id)
        if not row.get("recipe"):
            raise RecipeError("This request has no runnable recipe yet")
        status, output, error = "succeeded", None, None
        try:
            output = execute_recipe(row["recipe"], db=self._db, company_id=self._company_id)
        except Exception as exc:
            status, error = "failed", type(exc).__name__
        preview = _one(self._db.table("automation_recipe_previews").insert({
            "company_id": self._company_id,
            "recipe_id": recipe_id,
            "recipe_sha256": row["recipe_sha256"],
            "status": status,
            "output": output,
            "error": error,
            "ran_by": user_id,
        }).execute())
        return {"preview": preview, "progress": self.trust_progress(row)}

    def trust_progress(self, row: dict) -> dict:
        res = (self._db.table("automation_recipe_previews").select("id")
               .eq("company_id", self._company_id).eq("recipe_id", row["id"])
               .eq("recipe_sha256", row["recipe_sha256"]).eq("status", "succeeded")
               .execute()).data
        done = len(res) if isinstance(res, list) else 0
        needed = int(row.get("required_previews") or DEFAULT_REQUIRED_PREVIEWS)
        return {"successful_previews": done, "required_previews": needed,
                "eligible_for_approval": done >= needed,
                "trust_level": row.get("trust_level")}

    # ── Trust ────────────────────────────────────────────────────────────────

    def approve(self, recipe_id: str, user_id: str, role: str, reason: str | None) -> dict:
        if role != "owner":
            raise TrustNotEarned("Only the owner can approve an automation")
        row = self.get(recipe_id)
        if not row.get("recipe"):
            raise TrustNotEarned("There is no recipe to approve")
        progress = self.trust_progress(row)
        if not progress["eligible_for_approval"]:
            raise TrustNotEarned(
                f"Needs {progress['required_previews']} successful previews of this version "
                f"(has {progress['successful_previews']})")
        updated = _one(self._db.table("automation_recipes").update({
            "trust_level": "notify", "approved_by": user_id, "approved_at": _now(),
            "updated_at": _now(),
        }).eq("company_id", self._company_id).eq("id", recipe_id)
            .eq("recipe_sha256", row["recipe_sha256"]).execute())
        self._audit(user_id, "feature_recipe_approved",
                    {"recipe_id": recipe_id, "recipe_sha256": row["recipe_sha256"],
                     "previews": progress["successful_previews"]}, reason)
        return updated

    def retire(self, recipe_id: str, user_id: str, role: str) -> dict:
        if role not in ("owner", "manager"):
            raise TrustNotEarned("Only the owner or a manager can switch this off")
        self.get(recipe_id)
        updated = _one(self._db.table("automation_recipes").update({
            "trust_level": "retired", "updated_at": _now(),
        }).eq("company_id", self._company_id).eq("id", recipe_id).execute())
        self._audit(user_id, "feature_recipe_retired", {"recipe_id": recipe_id}, None)
        return updated

    # ── Trusted run (notify level) ──────────────────────────────────────────

    async def run(self, recipe_id: str, actor: str) -> dict:
        from app.safety.kill_switch import KillSwitch, AutomationPausedError

        state = KillSwitch(self._db).state(self._company_id)
        if state.paused:
            raise AutomationPausedError(self._company_id, "feature_recipe_run", state.source)
        row = self.get(recipe_id)
        if row.get("trust_level") != "notify" or not row.get("approved_by"):
            raise TrustNotEarned("This automation has not earned trust yet; run a preview")
        if recipe_sha256(validate_recipe(row["recipe"])) != row.get("recipe_sha256"):
            raise TrustNotEarned("Recipe changed since approval")
        result = execute_recipe(row["recipe"], db=self._db, company_id=self._company_id)
        output = result["output"]
        draft_id = None
        if output["type"] == "draft_email":
            from app.actions.approval_queue import ApprovalQueue
            draft_id = await ApprovalQueue(self._db).enqueue(
                company_id=self._company_id, action_type="draft_customer_email",
                content=output["draft"], created_by="ai",
            )
        self._audit(actor, "feature_recipe_run",
                    {"recipe_id": recipe_id, "output": output["type"], "draft_id": draft_id},
                    output["summary"], level="notify")
        return {"output": output, "steps": result["steps"], "draft_id": draft_id}

    def _audit(self, actor: str, action_type: str, data: dict, reason: str | None,
               level: str = "control") -> None:
        try:
            log_action_sync(self._db, company_id=self._company_id, actor=actor,
                            action_type=action_type, autonomy_level=level,
                            payload=data, status="executed", reason=reason)
        except Exception:
            log.warning("Feature-builder audit write failed for %s", action_type)
