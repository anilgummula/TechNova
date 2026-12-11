"""Health monitor: probes every live deployment through the deployer; 3 failed checks in a row open an incident."""
import asyncio
from datetime import datetime, timezone
import httpx
from . import deploy
from .config import settings
from .db import db

THRESHOLD = 3
_fails: dict[str, int] = {}


def now():
    return datetime.now(timezone.utc)


async def notify(text: str):
    if not settings.incident_webhook_url:
        return
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            await c.post(settings.incident_webhook_url, json={"text": text, "content": text})
    except httpx.HTTPError:
        pass


async def check_once():
    if not deploy.enabled():
        return
    apps = (await deploy.dc("GET", "/apps", timeout=90))["apps"]
    by = {(a["slug"], a["env"]): a for a in apps}
    for d in [x async for x in db.deployments.find({"status": "live"})]:
        did, key = str(d["_id"]), f"{d['slug']}:{d['env']}"
        a = by.get((d["slug"], d["env"]))
        healthy = bool(a and a["healthy"])
        detail = (a or {}).get("detail", "container missing")
        inc = await db.incidents.find_one({"deployment_id": did, "status": "open"})
        if healthy:
            _fails[key] = 0
            if inc:
                await db.incidents.update_one({"_id": inc["_id"]}, {"$set": {"status": "resolved", "resolved_at": now()}})
                await notify(f"RESOLVED: {d['slug']} ({d['env']}) is healthy again")
        else:
            _fails[key] = _fails.get(key, 0) + 1
            if _fails[key] >= THRESHOLD and not inc:
                await db.incidents.insert_one({
                    "project_id": d["project_id"], "deployment_id": did, "slug": d["slug"], "env": d["env"],
                    "url": d["url"], "status": "open", "detail": detail, "opened_at": now()})
                await notify(f"INCIDENT: {d['slug']} ({d['env']}) is unhealthy: {detail}")


async def loop():
    while True:
        try:
            await check_once()
        except Exception:
            pass  # a monitor hiccup must never take the API down
        await asyncio.sleep(max(15, settings.monitor_interval))
