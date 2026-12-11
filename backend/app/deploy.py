"""Deployment controller (backend side): records, approval gates, and calls to the deployer.

Rules enforced here, server-side:
  * staging: needs a linked repo; a task must have passed QA (or you deploy the default branch HEAD)
  * production: only by promoting a live staging deployment (same immutable image, no rebuild)
    and only after the founder approves it
  * rollback: re-deploys the previous successful image, no rebuild
"""
import asyncio
from datetime import datetime, timezone
from bson import ObjectId
import httpx
from . import github as gh
from . import secrets
from .config import settings
from .db import db


class DeployError(Exception):
    pass


_TRANSPORT = None  # tests
_locks: dict[str, asyncio.Lock] = {}
_tasks: set = set()
ACTIVE = ("queued", "building", "deploying")


def now():
    return datetime.now(timezone.utc)


def enabled() -> bool:
    return bool(settings.deployer_url and settings.deployer_key)


def host_for(slug: str, env: str) -> str:
    return f"{slug}-staging.{settings.apps_base_domain}" if env == "staging" else f"{slug}.{settings.apps_base_domain}"


def url_for(host: str) -> str:
    if settings.apps_tls:
        return f"https://{host}"
    return f"http://{host}" + (f":{settings.apps_http_port}" if settings.apps_http_port != 80 else "")


def app_slug(project: dict) -> str:
    return project["slug"][:40].strip("-") or "app"


async def dc(method: str, path: str, timeout: float = 1000, **kw) -> dict:
    if not enabled():
        raise DeployError("Deployer not configured (DEPLOYER_URL / DEPLOYER_KEY)")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10), transport=_TRANSPORT) as c:
            r = await c.request(method, settings.deployer_url + path,
                                headers={"X-Deployer-Key": settings.deployer_key}, **kw)
    except httpx.HTTPError as e:
        raise DeployError(f"Deployer unreachable: {type(e).__name__}")
    if r.status_code >= 300:
        try:
            msg = r.json().get("detail", r.text[:300])
        except Exception:
            msg = r.text[:300]
        raise DeployError(str(msg)[:1500])
    return r.json()


def out(d: dict) -> dict:
    d["id"] = str(d.pop("_id"))
    return d


async def get_dep(pid: str, did: str) -> dict:
    try:
        d = await db.deployments.find_one({"_id": ObjectId(did), "project_id": pid})
    except Exception:
        d = None
    if not d:
        raise DeployError("Deployment not found")
    return d


async def _busy(pid: str, env: str) -> bool:
    return any([d async for d in db.deployments.find({"project_id": pid, "env": env})
                if d["status"] in ACTIVE])


async def _new(project: dict, env: str, status: str, user_id: str, **fields) -> dict:
    slug = app_slug(project)
    host = host_for(slug, env)
    doc = {"project_id": str(project["_id"]), "slug": slug, "env": env, "status": status, "kind": "deploy",
           "host": host, "url": url_for(host), "repo": project.get("repo_full_name"), "task_id": None,
           "commit": None, "image": None, "port": None, "health_path": "/", "env_vars": {}, "compat": False,
           "log": "", "rolled_back": False, "created_by": user_id, "approved_by": None,
           "created_at": now(), "updated_at": now(), **fields}
    res = await db.deployments.insert_one(doc)
    doc["_id"] = res.inserted_id
    return doc


def schedule(dep_id: str):
    t = asyncio.create_task(run_deployment(dep_id))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


async def request_staging(project: dict, user_id: str, task_id: str | None) -> dict:
    repo = project.get("repo_full_name")
    if not repo:
        raise DeployError("Link a GitHub repo to this project first")
    pid = str(project["_id"])
    if await _busy(pid, "staging"):
        raise DeployError("A staging deployment is already in progress")
    if task_id:
        try:
            t = await db.tasks.find_one({"_id": ObjectId(task_id), "project_id": pid})
        except Exception:
            t = None
        if not t or not t.get("commit"):
            raise DeployError("Task not found or has no commit")
        if t.get("verdict") != "pass":
            raise DeployError("Only QA-passed tasks can be deployed")
        commit = t["commit"]
    else:
        commit = await gh.branch_sha(repo, await gh.default_branch(repo))
    dep = await _new(project, "staging", "queued", user_id, task_id=task_id, commit=commit)
    schedule(str(dep["_id"]))
    return dep


async def promote(project: dict, user_id: str, did: str) -> dict:
    pid = str(project["_id"])
    src = await get_dep(pid, did)
    if src["env"] != "staging" or src["status"] != "live":
        raise DeployError("Only a live staging deployment can be promoted")
    for d in [x async for x in db.deployments.find({"project_id": pid, "env": "production"})]:
        if d["status"] == "pending_approval":
            raise DeployError("A production release is already waiting for approval")
    return await _new(project, "production", "pending_approval", user_id, task_id=src.get("task_id"),
                      commit=src["commit"], image=src["image"], port=src["port"],
                      health_path=src["health_path"], env_vars=src["env_vars"], compat=src["compat"],
                      source_deployment=str(src["_id"]))


async def approve(project: dict, user_id: str, did: str) -> dict:
    pid = str(project["_id"])
    d = await get_dep(pid, did)
    if d["status"] != "pending_approval":
        raise DeployError("Nothing to approve")
    if await _busy(pid, d["env"]):
        raise DeployError("Another deployment is in progress for this environment")
    await db.deployments.update_one({"_id": d["_id"]}, {"$set": {
        "status": "queued", "approved_by": user_id, "updated_at": now()}})
    schedule(str(d["_id"]))
    d["status"] = "queued"
    return d


async def reject(project: dict, user_id: str, did: str) -> dict:
    d = await get_dep(str(project["_id"]), did)
    if d["status"] != "pending_approval":
        raise DeployError("Nothing to reject")
    await db.deployments.update_one({"_id": d["_id"]}, {"$set": {
        "status": "rejected", "approved_by": user_id, "updated_at": now()}})
    d["status"] = "rejected"
    return d


async def rollback(project: dict, user_id: str, did: str) -> dict:
    pid = str(project["_id"])
    cur = await get_dep(pid, did)
    if cur["status"] != "live":
        raise DeployError("Only the live deployment can be rolled back")
    if await _busy(pid, cur["env"]):
        raise DeployError("Another deployment is in progress for this environment")
    prev = [d async for d in db.deployments.find({"project_id": pid, "env": cur["env"]})
            if d["status"] == "superseded" and d.get("image") and d["created_at"] < cur["created_at"]]
    if not prev:
        raise DeployError("No earlier successful release to roll back to")
    p = max(prev, key=lambda d: d["created_at"])
    dep = await _new(project, cur["env"], "queued", user_id, kind="rollback", task_id=p.get("task_id"),
                     commit=p["commit"], image=p["image"], port=p["port"], health_path=p["health_path"],
                     env_vars=p["env_vars"], compat=p["compat"], approved_by=user_id)
    schedule(str(dep["_id"]))
    return dep


async def _set(dep_id, **f):
    await db.deployments.update_one({"_id": ObjectId(dep_id)}, {"$set": {**f, "updated_at": now()}})


async def run_deployment(dep_id: str):
    dep = await db.deployments.find_one({"_id": ObjectId(dep_id)})
    key = f"{dep['project_id']}:{dep['env']}"
    async with _locks.setdefault(key, asyncio.Lock()):
        try:
            if not dep.get("image"):  # staging: build the immutable artifact once
                await _set(dep_id, status="building")
                src = await gh.zipball(dep["repo"], dep["commit"])
                b = await dc("POST", "/build", files={"source": ("src.zip", src)},
                             data={"slug": dep["slug"], "version": dep["commit"][:12]})
                dep.update(image=b["image"], port=b["port"], health_path=b["health_path"],
                           env_vars=b["env"], compat=b["compat"])
                await _set(dep_id, image=b["image"], port=b["port"], health_path=b["health_path"],
                           env_vars=b["env"], compat=b["compat"], log=b.get("log_tail", "")[-3000:])
            await _set(dep_id, status="deploying")
            sec = await secrets.load(dep["project_id"], dep["env"])  # decrypted only here, never stored
            r = await dc("POST", "/deploy", timeout=300, json={
                "slug": dep["slug"], "env": dep["env"], "image": dep["image"], "host": dep["host"],
                "port": dep["port"], "health_path": dep["health_path"], "env_vars": {**dep["env_vars"], **sec},
                "compat": dep["compat"]})
            if r["status"] == "live":
                for o in [x async for x in db.deployments.find({"project_id": dep["project_id"], "env": dep["env"]})]:
                    if o["status"] == "live" and str(o["_id"]) != dep_id:
                        await _set(str(o["_id"]), status="rolled_back" if dep["kind"] == "rollback" else "superseded")
                await _set(dep_id, status="live", log=secrets.mask(r.get("log", ""), sec))
            else:
                await _set(dep_id, status="failed", rolled_back=bool(r.get("rolled_back")),
                           log=secrets.mask(r.get("log", ""), sec))
        except (DeployError, gh.GitHubError, secrets.SecretsError) as e:
            await _set(dep_id, status="failed", log=str(e)[:3000])
        except Exception as e:  # never leave a deployment stuck in a working state
            await _set(dep_id, status="failed", log=f"Unexpected error: {type(e).__name__}")


async def fail_interrupted():
    await db.deployments.update_many({"status": {"$in": list(ACTIVE)}}, {"$set": {
        "status": "failed", "log": "Interrupted by backend restart", "updated_at": now()}})
