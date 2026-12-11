from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from ..agents import VALID_PROVIDERS
from ..db import db
from ..security import current_user, audit

router = APIRouter(prefix="/agents", tags=["agents"])


class AgentPatch(BaseModel):
    provider: str | None = None
    model: str | None = None


@router.get("")
async def list_agents(user=Depends(current_user)):
    return [{k: v for k, v in a.items() if k != "_id"} async for a in db.agents.find()]


@router.patch("/{key}")
async def update_agent(key: str, body: AgentPatch, user=Depends(current_user)):
    changes = body.model_dump(exclude_none=True)
    if "provider" in changes and changes["provider"] not in VALID_PROVIDERS:
        raise HTTPException(400, "Unknown provider")
    a = await db.agents.find_one_and_update({"key": key}, {"$set": changes}, return_document=True)
    if not a:
        raise HTTPException(404, "Unknown agent")
    await audit(str(user["_id"]), "agent.update", key, changes)
    a.pop("_id")
    return a
