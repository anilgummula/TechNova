import re
from datetime import datetime, timezone
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError
from ..db import db
from ..security import current_user, audit

router = APIRouter(prefix="/projects", tags=["projects"])


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    repo_url: str = Field(default="", max_length=300)


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    repo_url: str | None = Field(default=None, max_length=300)
    status: str | None = Field(default=None, pattern="^(active|paused|archived)$")


def out(p: dict) -> dict:
    p["id"] = str(p.pop("_id"))
    p["owner_id"] = str(p["owner_id"])
    return p


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "project"


def oid(v: str) -> ObjectId:
    try:
        return ObjectId(v)
    except Exception:
        raise HTTPException(404, "Not found")


@router.get("")
async def list_projects(user=Depends(current_user)):
    cur = db.projects.find({"owner_id": user["_id"]}).sort("created_at", -1)
    return [out(p) async for p in cur]


@router.post("", status_code=201)
async def create_project(body: ProjectIn, user=Depends(current_user)):
    doc = {"owner_id": user["_id"], "name": body.name, "slug": slugify(body.name),
           "description": body.description, "repo_url": body.repo_url,
           "status": "active", "environment": "none", "deployment": None,
           "created_at": datetime.now(timezone.utc)}
    try:
        res = await db.projects.insert_one(doc)
    except DuplicateKeyError:
        raise HTTPException(409, "A project with this name already exists")
    await audit(str(user["_id"]), "project.create", str(res.inserted_id))
    doc["_id"] = res.inserted_id
    return out(doc)


@router.get("/{pid}")
async def get_project(pid: str, user=Depends(current_user)):
    p = await db.projects.find_one({"_id": oid(pid), "owner_id": user["_id"]})
    if not p:
        raise HTTPException(404, "Not found")
    return out(p)


@router.patch("/{pid}")
async def patch_project(pid: str, body: ProjectPatch, user=Depends(current_user)):
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(400, "Nothing to update")
    p = await db.projects.find_one_and_update(
        {"_id": oid(pid), "owner_id": user["_id"]}, {"$set": changes}, return_document=True)
    if not p:
        raise HTTPException(404, "Not found")
    await audit(str(user["_id"]), "project.update", pid, changes)
    return out(p)


@router.delete("/{pid}", status_code=204)
async def delete_project(pid: str, user=Depends(current_user)):
    res = await db.projects.delete_one({"_id": oid(pid), "owner_id": user["_id"]})
    if not res.deleted_count:
        raise HTTPException(404, "Not found")
    await db.messages.delete_many({"project_id": pid})
    await db.files.delete_many({"project_id": pid})
    await db.tasks.delete_many({"project_id": pid})
    await db.project_files.delete_many({"project_id": pid})
    await db.project_workspace.delete_many({"project_id": pid})
    await db.project_memory.delete_many({"project_id": pid})
    await audit(str(user["_id"]), "project.delete", pid)
