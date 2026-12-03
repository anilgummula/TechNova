from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from .. import qa
from ..db import db
from ..security import current_user, audit
from .chat import own_project

router = APIRouter(tags=["qa"])


@router.get("/projects/{pid}/runs")
async def list_runs(pid: str, user=Depends(current_user)):
    await own_project(pid, user)
    out = []
    async for r in db.test_runs.find({"project_id": pid}).sort("created_at", -1).limit(30):
        r["id"] = str(r.pop("_id"))
        out.append(r)
    return out


@router.post("/projects/{pid}/tasks/{tid}/run-tests")
async def rerun(pid: str, tid: str, user=Depends(current_user)):
    await own_project(pid, user)
    if not qa.enabled():
        raise HTTPException(400, "Runner not configured (RUNNER_URL / RUNNER_KEY)")
    try:
        t = await db.tasks.find_one({"_id": ObjectId(tid), "project_id": pid})
    except Exception:
        t = None
    if not t or not t.get("commit") or not t.get("repo"):
        raise HTTPException(400, "Task has no commit to test")
    run = await qa.run_tests(pid, tid, t["repo"], t["commit"])
    await audit(str(user["_id"]), "tests.run", pid, {"task": tid, "status": run["status"]})
    return run
