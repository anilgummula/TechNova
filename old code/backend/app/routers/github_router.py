import io
import os
import zipfile
from datetime import datetime, timezone
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from .. import github as gh
from ..config import settings
from ..db import db
from ..security import current_user, audit
from .projects import oid

router = APIRouter(tags=["github"])

SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", ".next", "__MACOSX"}
MAX_IMPORT_FILES, MAX_IMPORT_FILE, MAX_IMPORT_TOTAL = 150, 1_000_000, 8_000_000


class RepoIn(BaseModel):
    mode: str = Field(pattern="^(create|link)$")
    name: str = Field(default="", max_length=80)
    repo: str = Field(default="", max_length=200)
    private: bool = True


async def project_for(pid: str, user) -> dict:
    p = await db.projects.find_one({"_id": oid(pid), "owner_id": user["_id"]})
    if not p:
        raise HTTPException(404, "Not found")
    return p


def linked(p: dict) -> str:
    if not p.get("repo_full_name"):
        raise HTTPException(400, "Link or create a GitHub repo for this project first")
    return p["repo_full_name"]


@router.get("/github/status")
async def status(user=Depends(current_user)):
    if not gh.configured():
        return {"configured": False}
    return {"configured": True, "login": await gh.me(), "org": settings.github_org or None}


@router.get("/projects/{pid}/repo")
async def repo_info(pid: str, user=Depends(current_user)):
    p = await project_for(pid, user)
    full = p.get("repo_full_name")
    if not full:
        return {"linked": False}
    return {"linked": True, "repo": full, "url": f"https://github.com/{full}",
            "branches": await gh.branches(full), "prs": await gh.open_prs(full)}


@router.post("/projects/{pid}/repo", status_code=201)
async def set_repo(pid: str, body: RepoIn, user=Depends(current_user)):
    p = await project_for(pid, user)
    if body.mode == "create":
        r = await gh.create_repo(body.name or p["slug"], body.private, p.get("description", ""))
    else:
        r = await gh.get_repo(gh.parse_repo(body.repo))
    full = r["full_name"]
    await db.projects.update_one({"_id": p["_id"]}, {"$set": {
        "repo_full_name": full, "repo_url": f"https://github.com/{full}"}})
    await audit(str(user["_id"]), f"repo.{body.mode}", pid, {"repo": full})
    return {"repo": full, "url": f"https://github.com/{full}"}


@router.post("/projects/{pid}/tasks/{tid}/merge")
async def merge(pid: str, tid: str, user=Depends(current_user)):
    await project_for(pid, user)
    try:
        t = await db.tasks.find_one({"_id": ObjectId(tid), "project_id": pid})
    except Exception:
        t = None
    if not t:
        raise HTTPException(404, "Not found")
    if t.get("status") == "merged":
        raise HTTPException(409, "Already merged")
    if t.get("verdict") != "pass" or not t.get("pr_number") or not t.get("repo"):
        raise HTTPException(400, "Only QA-passed tasks with a pull request can be merged")
    sha = await gh.merge_pr(t["repo"], t["pr_number"])
    await db.tasks.update_one({"_id": t["_id"]}, {"$set": {
        "status": "merged", "updated_at": datetime.now(timezone.utc)},
        "$push": {"handoffs": {"task_id": tid, "project_id": pid, "from": "founder", "to": "main",
                               "status": "merged", "summary": "Founder approved and merged",
                               "branch": t.get("branch"), "commit": sha,
                               "at": datetime.now(timezone.utc)}}})
    await audit(str(user["_id"]), "pr.merge", pid, {"task": tid, "pr": t["pr_number"]})
    return {"merged": True, "sha": sha}


@router.post("/projects/{pid}/files/{fid}/import", status_code=201)
async def import_zip(pid: str, fid: str, user=Depends(current_user)):
    """Safely unpack an uploaded ZIP onto a new branch and open a PR (never pushes to main)."""
    full = linked(await project_for(pid, user))
    f = await db.files.find_one({"_id": oid(fid), "project_id": pid})
    if not f or not f["name"].lower().endswith(".zip"):
        raise HTTPException(400, "Pick an uploaded .zip file")
    path = os.path.join(settings.upload_dir, pid, f["stored"])
    files, skipped, total = [], 0, 0
    try:
        with zipfile.ZipFile(path) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            names = [i.filename.replace("\\", "/") for i in infos]
            tops = {n.split("/")[0] for n in names}
            strip = len(tops) == 1 and all("/" in n for n in names)
            for i, name in zip(infos, names):
                rel = name.split("/", 1)[1] if strip else name
                segs = rel.split("/")
                if any(x in SKIP_DIRS for x in segs):
                    skipped += 1
                    continue
                try:
                    rel = gh.safe_path(rel)
                except gh.PolicyError:
                    skipped += 1
                    continue
                data = z.open(i).read(MAX_IMPORT_FILE + 1)
                total += len(data)
                if len(data) > MAX_IMPORT_FILE or total > MAX_IMPORT_TOTAL:
                    skipped += 1
                    continue
                files.append((rel, data))
    except (zipfile.BadZipFile, OSError):
        raise HTTPException(400, "Could not read that zip")
    if not files:
        raise HTTPException(400, "Nothing importable in this zip")
    if len(files) > MAX_IMPORT_FILES:
        raise HTTPException(400, f"Too many files ({len(files)} > {MAX_IMPORT_FILES})")
    base = await gh.default_branch(full)
    branch = "technova/import-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    await gh.create_branch(full, branch, base)
    sha = await gh.commit_files(full, branch, files, f"Import {f['name']}")
    pr = await gh.open_pr(full, branch, base, f"[TechNova] Import {f['name']}",
                          f"Imported {len(files)} file(s) from `{f['name']}`. Skipped {skipped}.")
    await audit(str(user["_id"]), "repo.import", pid, {"file": f["name"], "files": len(files), "pr": pr["number"]})
    return {"files": len(files), "skipped": skipped, "branch": branch, "commit": sha, "pr_url": pr["url"]}
