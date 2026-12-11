from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from .. import workspace as ws
from ..security import current_user, audit
from .github_router import project_for, linked

router = APIRouter(tags=["code"])


class FileIn(BaseModel):
    path: str = Field(min_length=1, max_length=200)
    content: str = Field(max_length=250000)


class PushIn(BaseModel):
    message: str = Field(default="", max_length=200)


@router.get("/projects/{pid}/code")
async def overview(pid: str, user=Depends(current_user)):
    p = await project_for(pid, user)
    meta = await ws.meta(pid)
    return {"files": await ws.list_files(pid), "repo": p.get("repo_full_name"),
            "last_push_url": meta.get("last_push_url"), "pending_deletes": len(meta.get("deleted", []))}


@router.get("/projects/{pid}/code/file")
async def read_file(pid: str, path: str, user=Depends(current_user)):
    await project_for(pid, user)
    r = await ws.get(pid, path)
    if not r:
        raise HTTPException(404, "File not found")
    return {"path": r["path"], "content": r["content"], "updated_by": r["updated_by"]}


@router.put("/projects/{pid}/code/file")
async def save_file(pid: str, body: FileIn, user=Depends(current_user)):
    await project_for(pid, user)
    path = await ws.put(pid, body.path, body.content, "founder")
    await audit(str(user["_id"]), "code.save", pid, {"path": path})
    return {"path": path}


@router.delete("/projects/{pid}/code/file", status_code=204)
async def remove_file(pid: str, path: str, user=Depends(current_user)):
    await project_for(pid, user)
    if not await ws.delete(pid, path):
        raise HTTPException(404, "File not found")
    await audit(str(user["_id"]), "code.delete", pid, {"path": path})


@router.post("/projects/{pid}/code/pull")
async def pull(pid: str, user=Depends(current_user)):
    full = linked(await project_for(pid, user))
    res = await ws.pull(pid, full)
    await audit(str(user["_id"]), "code.pull", pid, res)
    return res


@router.post("/projects/{pid}/code/push", status_code=201)
async def push(pid: str, body: PushIn, user=Depends(current_user)):
    full = linked(await project_for(pid, user))
    res = await ws.push(pid, full, body.message)
    await audit(str(user["_id"]), "code.push", pid, {"pr": res["pr_url"], "files": res["files"]})
    return res


@router.get("/projects/{pid}/code/zip")
async def download(pid: str, user=Depends(current_user)):
    p = await project_for(pid, user)
    data = await ws.to_zip(pid, p["slug"])
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{p["slug"]}.zip"'})
