from bson import ObjectId
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from .. import deploy
from ..config import settings
from ..db import db
from ..security import current_user, audit
from .github_router import project_for

router = APIRouter(tags=["deploy"])


class StagingIn(BaseModel):
    task_id: str | None = None


@router.get("/deploy/status")
async def status(user=Depends(current_user)):
    return {"configured": deploy.enabled(), "base_domain": settings.apps_base_domain,
            "http_port": settings.apps_http_port}


@router.get("/projects/{pid}/deployments")
async def list_deployments(pid: str, user=Depends(current_user)):
    await project_for(pid, user)
    items = [deploy.out(d) async for d in db.deployments.find({"project_id": pid}).sort("created_at", -1).limit(50)]
    return items


@router.post("/projects/{pid}/deployments", status_code=201)
async def staging(pid: str, body: StagingIn, user=Depends(current_user)):
    p = await project_for(pid, user)
    d = await deploy.request_staging(p, str(user["_id"]), body.task_id)
    await audit(str(user["_id"]), "deploy.staging.request", pid, {"commit": d["commit"], "task": body.task_id})
    return deploy.out(d)


@router.post("/projects/{pid}/deployments/{did}/promote", status_code=201)
async def promote(pid: str, did: str, user=Depends(current_user)):
    p = await project_for(pid, user)
    d = await deploy.promote(p, str(user["_id"]), did)
    await audit(str(user["_id"]), "deploy.promote.request", pid, {"from": did, "commit": d["commit"]})
    return deploy.out(d)


@router.post("/projects/{pid}/deployments/{did}/approve")
async def approve(pid: str, did: str, user=Depends(current_user)):
    p = await project_for(pid, user)
    d = await deploy.approve(p, str(user["_id"]), did)
    await audit(str(user["_id"]), "deploy.production.approve", pid, {"deployment": did, "commit": d["commit"]})
    return deploy.out(d)


@router.post("/projects/{pid}/deployments/{did}/reject")
async def reject(pid: str, did: str, user=Depends(current_user)):
    p = await project_for(pid, user)
    d = await deploy.reject(p, str(user["_id"]), did)
    await audit(str(user["_id"]), "deploy.production.reject", pid, {"deployment": did})
    return deploy.out(d)


@router.post("/projects/{pid}/deployments/{did}/rollback", status_code=201)
async def rollback(pid: str, did: str, user=Depends(current_user)):
    p = await project_for(pid, user)
    d = await deploy.rollback(p, str(user["_id"]), did)
    await audit(str(user["_id"]), "deploy.rollback", pid, {"from": did, "to_commit": d["commit"]})
    return deploy.out(d)


@router.get("/approvals")
async def approvals(user=Depends(current_user)):
    """Pending production releases across the founder's projects, with the evidence to decide."""
    out = []
    async for p in db.projects.find({"owner_id": user["_id"]}):
        pid = str(p["_id"])
        async for d in db.deployments.find({"project_id": pid, "status": "pending_approval"}):
            task = await db.tasks.find_one({"_id": ObjectId(d["task_id"])}) if d.get("task_id") else None
            run = None
            if task:
                async for r in db.test_runs.find({"task_id": d["task_id"]}).sort("created_at", -1).limit(1):
                    run = r
            stg = None
            if d.get("source_deployment"):
                stg = await db.deployments.find_one({"_id": ObjectId(d["source_deployment"])})
            out.append({"id": str(d["_id"]), "project_id": pid, "project": p["name"], "commit": d["commit"],
                        "host": d["host"], "url": d["url"], "created_at": d["created_at"],
                        "task_goal": task["goal"] if task else None,
                        "qa_verdict": task.get("verdict") if task else None,
                        "test_status": run["status"] if run else None,
                        "staging_url": stg["url"] if stg else None,
                        "staging_status": stg["status"] if stg else None})
    return out
