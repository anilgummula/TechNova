import re
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from .. import secrets
from ..db import db
from ..security import current_user, audit
from .github_router import project_for

router = APIRouter(tags=["secrets"])
NAME = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
RESERVED = {"PATH", "HOME", "USER", "SHELL", "LD_PRELOAD", "LD_LIBRARY_PATH", "PYTHONPATH", "NODE_OPTIONS"}
MAX_PER_PROJECT = 40


class SecretIn(BaseModel):
    env: str = Field(pattern="^(staging|production)$")
    name: str = Field(max_length=64)
    value: str = Field(min_length=1, max_length=4000)


@router.get("/projects/{pid}/secrets")
async def list_secrets(pid: str, user=Depends(current_user)):
    await project_for(pid, user)
    rows = [r async for r in db.project_secrets.find({"project_id": pid})]
    # names and timestamps only: values are never returned
    return sorted([{"env": r["env"], "name": r["name"], "updated_at": r["updated_at"]} for r in rows],
                  key=lambda x: (x["env"], x["name"]))


@router.put("/projects/{pid}/secrets")
async def set_secret(pid: str, body: SecretIn, user=Depends(current_user)):
    await project_for(pid, user)
    if not NAME.match(body.name) or body.name in RESERVED or body.name.startswith("TECHNOVA_"):
        raise HTTPException(400, "Name must be UPPER_SNAKE_CASE and not a reserved system variable")
    existing = [r async for r in db.project_secrets.find({"project_id": pid})]
    if len(existing) >= MAX_PER_PROJECT and not any(r["env"] == body.env and r["name"] == body.name for r in existing):
        raise HTTPException(400, f"Limit of {MAX_PER_PROJECT} secrets per project")
    enc = secrets.encrypt(body.value)
    await db.project_secrets.update_one(
        {"project_id": pid, "env": body.env, "name": body.name},
        {"$set": {"value_enc": enc, "updated_at": datetime.now(timezone.utc)}}, upsert=True)
    await audit(str(user["_id"]), "secret.set", pid, {"env": body.env, "name": body.name})  # never the value
    return {"env": body.env, "name": body.name}


@router.delete("/projects/{pid}/secrets/{env}/{name}", status_code=204)
async def delete_secret(pid: str, env: str, name: str, user=Depends(current_user)):
    await project_for(pid, user)
    res = await db.project_secrets.delete_one({"project_id": pid, "env": env, "name": name})
    if not res.deleted_count:
        raise HTTPException(404, "Not found")
    await audit(str(user["_id"]), "secret.delete", pid, {"env": env, "name": name})
