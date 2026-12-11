from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends
from .. import deploy, github as gh
from ..config import settings
from ..db import db, redis
from ..security import current_user
import httpx

router = APIRouter(tags=["ops"])


@router.get("/usage")
async def usage(days: int = 30, user=Depends(current_user)):
    days = min(max(days, 1), 90)
    now = datetime.now(timezone.utc)
    mine = {str(p["_id"]) async for p in db.projects.find({"owner_id": user["_id"]})}
    rows = [r async for r in db.api_usage.find({"created_at": {"$gte": now - timedelta(days=days)}})
            if r["project_id"] in mine]
    by, day, total = {}, {}, {"calls": 0, "input": 0, "output": 0}
    for r in rows:
        k = (r["agent"], r["provider"], r["model"])
        a = by.setdefault(k, {"agent": k[0], "provider": k[1], "model": k[2], "calls": 0, "input": 0, "output": 0})
        for t, v in ((a, r), (total, r)):
            t["calls"] += 1
            t["input"] += r["input_tokens"]
            t["output"] += r["output_tokens"]
        d = r["created_at"].strftime("%Y-%m-%d")
        day[d] = day.get(d, 0) + r["input_tokens"] + r["output_tokens"]
    today = now.strftime("%Y-%m-%d")
    return {"days": days, "total": total, "by_agent": sorted(by.values(), key=lambda x: -(x["input"] + x["output"])),
            "by_day": [{"day": k, "tokens": v} for k, v in sorted(day.items())],
            "today_tokens": day.get(today, 0), "daily_cap": settings.daily_token_cap}


@router.get("/audit")
async def audit_log(limit: int = 100, user=Depends(current_user)):
    cur = db.audit_events.find({"actor": str(user["_id"])}).sort("created_at", -1).limit(min(max(limit, 1), 200))
    return [{"action": e["action"], "target": e.get("target", ""), "detail": e.get("detail", {}),
             "at": e["created_at"]} async for e in cur]


@router.get("/incidents")
async def incidents(user=Depends(current_user)):
    mine = {str(p["_id"]): p["name"] async for p in db.projects.find({"owner_id": user["_id"]})}
    cur = db.incidents.find({}).sort("opened_at", -1).limit(40)
    return [{"id": str(i["_id"]), "project": mine[i["project_id"]], "env": i["env"], "status": i["status"],
             "detail": i["detail"], "url": i["url"], "opened_at": i["opened_at"],
             "resolved_at": i.get("resolved_at")} async for i in cur if i["project_id"] in mine]


async def _check(name: str, fn) -> dict:
    try:
        return {"name": name, "ok": True, "detail": str(await fn() or "ok")[:100]}
    except Exception as e:
        return {"name": name, "ok": False, "detail": (str(e) or type(e).__name__)[:100]}


async def _runner():
    async with httpx.AsyncClient(timeout=8) as c:
        r = await c.get(f"{settings.runner_url}/health", headers={"X-Runner-Key": settings.runner_key})
    if r.status_code != 200 or not r.json().get("docker"):
        raise RuntimeError("runner up but Docker unavailable" if r.status_code == 200 else f"HTTP {r.status_code}")
    return "docker ok"


@router.get("/infra/status")
async def infra(user=Depends(current_user)):
    async def mongo():
        await db.command("ping")

    async def redis_ping():
        await redis.ping()

    async def deployer():
        r = await deploy.dc("GET", "/health", timeout=8)
        if not r.get("docker"):
            raise RuntimeError("deployer up but Docker unavailable")
        return "docker ok"

    async def github():
        return f"signed in as {await gh.me()}"

    services = [await _check("MongoDB", mongo), await _check("Redis", redis_ping)]
    services.append(await _check("QA runner", _runner) if settings.runner_url else
                    {"name": "QA runner", "ok": False, "detail": "not configured"})
    services.append(await _check("Deployer", deployer) if deploy.enabled() else
                    {"name": "Deployer", "ok": False, "detail": "not configured"})
    services.append(await _check("GitHub", github) if gh.configured() else
                    {"name": "GitHub", "ok": False, "detail": "GITHUB_TOKEN not set"})
    keys = {"openai": bool(settings.openai_api_key), "anthropic": bool(settings.anthropic_api_key),
            "google": bool(settings.google_api_key)}
    apps, host = [], None
    if deploy.enabled():
        try:
            apps = (await deploy.dc("GET", "/apps", timeout=60))["apps"]
            host = await deploy.dc("GET", "/host", timeout=60)
        except deploy.DeployError:
            pass
    return {"services": services, "ai_keys": keys, "apps": apps, "host": host}
