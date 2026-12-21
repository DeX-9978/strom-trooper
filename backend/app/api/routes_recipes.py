"""Recipe routes: save/list/get/delete/apply with zero LLM calls (TASK-051)."""
from __future__ import annotations

import pandas as pd
from fastapi import APIRouter, HTTPException

from app.ops.registry import apply_operation
from app.services.dataset import DatasetNotFoundError, load_dataset
from app.services.diff import compute_diff
from app.services.recipes import delete_recipe, get_recipe, list_recipes, save_recipe

router = APIRouter(prefix="/api/recipes", tags=["recipes"])


@router.get("")
def get_all():
    return {"recipes": list_recipes()}


@router.post("")
def create(payload: dict):
    name = payload.get("name")
    steps = payload.get("steps")
    if not name or not steps:
        raise HTTPException(status_code=422, detail="name and steps are required")
    recipe = save_recipe(name, {"steps": steps}, payload.get("source_run_id"))
    return {"recipe_id": recipe["id"]}


@router.get("/{recipe_id}")
def get_one(recipe_id: str):
    recipe = get_recipe(recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="Recipe not found")
    return recipe


@router.delete("/{recipe_id}")
def remove(recipe_id: str):
    if not delete_recipe(recipe_id):
        raise HTTPException(status_code=404, detail="Recipe not found")
    return {"ok": True}


@router.post("/{recipe_id}/apply/{dataset_id}")
def apply_recipe(recipe_id: str, dataset_id: str):
    """Apply a recipe to a dataset with zero LLM calls (REQ-020)."""
    recipe = get_recipe(recipe_id)
    if recipe is None:
        raise HTTPException(status_code=404, detail="Recipe not found")
    try:
        df = load_dataset(dataset_id)
    except DatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Dataset not found") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Could not parse dataset: {exc}") from exc
    from app.services.recipes import map_recipe_to_dataset

    mapping, skipped = map_recipe_to_dataset(recipe["plan"], list(df.columns))
    df_before = df.copy()
    stats_by_step = []
    for step in mapping["steps"]:
        try:
            df, stats = apply_operation(step["operation"], df, {**step.get("params", {}), "columns": step.get("columns", [])})
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail=f"Step '{step.get('id')}' failed: {exc}") from exc
        stats_by_step.append({"id": step.get("id"), "operation": step["operation"], "stats": stats})
    diff = compute_diff(df_before, df, {"operation": "recipe", "columns": []}, id_col="_rid")
    return {"steps_applied": len(mapping["steps"]), "steps_skipped": skipped, "per_step": stats_by_step, "diff": diff}
