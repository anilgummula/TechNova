from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from ..db import db
from ..orchestrator import handle_message
from ..security import current_user
from .projects import oid

router = APIRouter(prefix="/projects/{pid}/messages", tags=["chat"])


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


def out(m: dict) -> dict:
    m["id"] = str(m.pop("_id"))
    return m


async def own_project(pid: str, user):
    if not await db.projects.find_one({"_id": oid(pid), "owner_id": user["_id"]}, {"_id": 1}):
        raise HTTPException(404, "Not found")


@router.get("")
async def history(pid: str, user=Depends(current_user)):
    await own_project(pid, user)
    cur = db.messages.find({"project_id": pid}).sort("created_at", 1).limit(200)
    return [out(m) async for m in cur]


@router.post("", status_code=201)
async def send(pid: str, body: MessageIn, user=Depends(current_user)):
    await own_project(pid, user)
    doc = {"project_id": pid, "author": "founder", "text": body.text,
           "created_at": datetime.now(timezone.utc)}
    res = await db.messages.insert_one(doc)
    doc["id"] = str(res.inserted_id)
    doc.pop("_id", None)
    return [doc] + await handle_message(pid, body.text)
