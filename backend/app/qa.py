"""QA bridge: download the PR commit, send it to the sandboxed runner, store the evidence."""
from datetime import datetime, timezone
from bson import ObjectId
import httpx
from . import github as gh
from .config import settings
from .db import db


def enabled() -> bool:
    return bool(settings.runner_url)


async def run_tests(pid: str, task_id: str, repo: str | None, sha: str | None, data: bytes | None = None) -> dict | None:
    if not enabled():
        return None
    started = datetime.now(timezone.utc)
    try:
        if not settings.runner_key:
            raise RuntimeError("RUNNER_KEY is not set")
        if data is None:
            data = await gh.zipball(repo, sha)
        async with httpx.AsyncClient(timeout=httpx.Timeout(900.0, connect=10.0)) as c:
            r = await c.post(f"{settings.runner_url}/run", files={"source": ("src.zip", data)},
                             headers={"X-Runner-Key": settings.runner_key})
        if r.status_code >= 300:
            try:
                msg = r.json().get("detail", r.text[:200])
            except Exception:
                msg = r.text[:200]
            raise RuntimeError(f"runner {r.status_code}: {msg}")
        run = r.json()
    except gh.GitHubError as e:
        run = {"status": "error", "error": str(e), "security": [], "log_tail": ""}
    except (httpx.HTTPError, RuntimeError) as e:
        run = {"status": "error", "error": f"Runner unavailable: {str(e)[:200] or type(e).__name__}",
               "security": [], "log_tail": ""}
    run.update(project_id=pid, task_id=task_id, repo=repo, commit=sha, created_at=started)
    res = await db.test_runs.insert_one(dict(run))
    run["id"] = str(res.inserted_id)
    run.pop("_id", None)
    await db.tasks.update_one({"_id": ObjectId(task_id)}, {"$set": {"test_status": run["status"]}})
    return run


def summary_line(run: dict) -> str:
    st = run["status"]
    if st == "error":
        return f"Test run could not complete: {run.get('error', 'unknown error')}"
    t = (run.get("test") or {}).get("seconds")
    line = f"Test run: {st.upper().replace('_', ' ')} ({run.get('stack') or 'no stack'}" + (f", tests {t}s" if t else "") + ")"
    if run.get("security"):
        line += f"\nSecurity scan: {len(run['security'])} possible secret(s) found"
    else:
        line += "\nSecurity scan: no secrets found"
    return line


def evidence(run: dict | None) -> str:
    if not run:
        return "AUTOMATED TEST EVIDENCE: none (runner not configured)."
    if run["status"] == "error":
        return f"AUTOMATED TEST EVIDENCE: unavailable ({run.get('error')}). Say so in your summary."
    sec = ", ".join(f"{x['file']}:{x['line']} ({x['kind']})" for x in run.get("security", [])) or "none"
    return (f"AUTOMATED TEST EVIDENCE (real run in an isolated container):\nstatus: {run['status']}, "
            f"stack: {run.get('stack')}\nsecret scan: {sec}\nlog tail:\n{run.get('log_tail', '')[-3000:]}")


def hard_findings(run: dict | None) -> list[str]:
    """Facts that fail a task no matter what the model says."""
    if not run:
        return []
    out = []
    if run["status"] in ("failed", "setup_failed", "timeout"):
        out.append(f"Automated tests {run['status'].replace('_', ' ')}. Log tail:\n{run.get('log_tail', '')[-1500:]}")
    if run.get("security"):
        out.append("Possible secrets committed: " + ", ".join(
            f"{x['file']}:{x['line']} ({x['kind']})" for x in run["security"][:10]) + ". Remove them and use env vars.")
    return out
