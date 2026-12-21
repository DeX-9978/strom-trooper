"""Recipe storage and LLM-free reapplication (TASK-046, REQ-020).

Recipes are stored as JSON files under {data_dir}/recipes/ (no database, CON-003).
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from app.core.config import get_settings


def recipes_root() -> Path:
    root = Path(get_settings().data_dir) / "recipes"
    root.mkdir(parents=True, exist_ok=True)
    return root


def save_recipe(name: str, plan: dict[str, Any], source_run_id: str) -> dict[str, Any]:
    recipe_id = uuid.uuid4().hex[:12]
    recipe = {
        "id": recipe_id,
        "name": name,
        "plan": plan,
        "source_run_id": source_run_id,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (recipes_root() / f"{recipe_id}.json").write_text(
        json.dumps(recipe, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return recipe


def list_recipes() -> list[dict[str, Any]]:
    out = []
    for p in sorted(recipes_root().glob("*.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue
    return out


def get_recipe(recipe_id: str) -> Optional[dict[str, Any]]:
    p = recipes_root() / f"{recipe_id}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def delete_recipe(recipe_id: str) -> bool:
    p = recipes_root() / f"{recipe_id}.json"
    if p.exists():
        p.unlink()
        return True
    return False


def map_recipe_to_dataset(plan: dict[str, Any], dataset_columns: list[str]) -> tuple[dict[str, Any], list[str]]:
    """Map recipe steps onto a new dataset's columns by exact name (REQ-020).

    Returns (mapped_plan, skipped_step_ids). Unmapped steps are skipped and reported.
    """
    columns = set(dataset_columns)
    mapped_steps = []
    skipped = []
    for step in plan.get("steps", []):
        step_columns = step.get("columns", [])
        if step_columns and all(c in columns for c in step_columns):
            mapped_steps.append(step)
        elif not step_columns:
            mapped_steps.append(step)  # dataset-wide ops (dedup, null rows) always map
        else:
            skipped.append(step.get("id", "?"))
    mapped_plan = {"run_id": plan.get("run_id", ""), "steps": mapped_steps}
    # recompute contiguous orders
    for i, step in enumerate(mapped_steps, start=1):
        step["order"] = i
    return mapped_plan, skipped
