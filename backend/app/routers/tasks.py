from datetime import datetime, timezone
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from ..db import db
from ..security import current_user, audit
from .chat import own_project

router = APIRouter(tags=["tasks"])


class MemoryIn(BaseModel):
    notes: str = Field(max_length=8000)


def task_out(t: dict) -> dict:
    t["id"] = str(t.pop("_id"))
    return t


@router.get("/projects/{pid}/tasks")
async def list_tasks(pid: str, user=Depends(current_user)):
    await own_project(pid, user)
    cur = db.tasks.find({"project_id": pid}).sort("created_at", -1).limit(50)
    return [task_out(t) async for t in cur]


@router.get("/projects/{pid}/tasks/{tid}")
async def get_task(pid: str, tid: str, user=Depends(current_user)):
    await own_project(pid, user)
    try:
        t = await db.tasks.find_one({"_id": ObjectId(tid), "project_id": pid})
    except Exception:
        t = None
    if not t:
        raise HTTPException(404, "Not found")
    return task_out(t)


@router.get("/projects/{pid}/memory")
async def get_memory(pid: str, user=Depends(current_user)):
    await own_project(pid, user)
    m = await db.project_memory.find_one({"project_id": pid})
    return {"notes": (m or {}).get("notes", "")}


@router.put("/projects/{pid}/memory")
async def put_memory(pid: str, body: MemoryIn, user=Depends(current_user)):
    await own_project(pid, user)
    await db.project_memory.update_one(
        {"project_id": pid},
        {"$set": {"notes": body.notes, "updated_at": datetime.now(timezone.utc)}}, upsert=True)
    await audit(str(user["_id"]), "memory.update", pid)
    return {"notes": body.notes}
