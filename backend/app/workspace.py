"""Project code workspace: the files you see and edit in the Code tab.

Jarvis saves what he writes here, you can edit by hand, and "Push to GitHub" opens a pull request
(never a direct push to main). Text files only.
"""
import io
import zipfile
from datetime import datetime, timezone
from . import github as gh
from .db import db

MAX_FILES, MAX_TOTAL = 200, 2_000_000
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", ".next", "__MACOSX", "dist", "build"}


def now():
    return datetime.now(timezone.utc)


async def rows(pid: str) -> list[dict]:
    return sorted([r async for r in db.project_files.find({"project_id": pid})], key=lambda r: r["path"])


async def list_files(pid: str) -> list[dict]:
    return [{"path": r["path"], "size": r["size"], "updated_at": r["updated_at"], "updated_by": r["updated_by"]}
            for r in await rows(pid)]


async def get(pid: str, path: str) -> dict | None:
    return await db.project_files.find_one({"project_id": pid, "path": gh.safe_path(path)})


async def put(pid: str, path: str, content: str, by: str) -> str:
    path = gh.safe_path(path)
    size = len(content.encode())
    if size > gh.MAX_FILE_BYTES:
        raise gh.PolicyError(f"{path} is too large ({size:,} bytes; limit {gh.MAX_FILE_BYTES:,})")
    cur = await rows(pid)
    old = next((r for r in cur if r["path"] == path), None)
    if not old and len(cur) >= MAX_FILES:
        raise gh.PolicyError(f"Workspace is full ({MAX_FILES} files)")
    if sum(r["size"] for r in cur) - (old["size"] if old else 0) + size > MAX_TOTAL:
        raise gh.PolicyError("Workspace size limit reached (2 MB of text)")
    await db.project_files.update_one(
        {"project_id": pid, "path": path},
        {"$set": {"content": content, "size": size, "updated_at": now(), "updated_by": by}}, upsert=True)
    await db.project_workspace.update_one({"project_id": pid}, {"$pull": {"deleted": path}}, upsert=True)
    return path


async def delete(pid: str, path: str) -> bool:
    path = gh.safe_path(path)
    res = await db.project_files.delete_one({"project_id": pid, "path": path})
    if res.deleted_count:
        await db.project_workspace.update_one({"project_id": pid}, {"$addToSet": {"deleted": path}}, upsert=True)
    return bool(res.deleted_count)


async def replace_many(pid: str, changes: list[tuple[str, bytes]], by: str) -> None:
    for path, data in changes:
        await put(pid, path, data.decode(errors="replace"), by)


async def meta(pid: str) -> dict:
    return await db.project_workspace.find_one({"project_id": pid}) or {}


async def to_zip(pid: str, folder: str = "project") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for r in await rows(pid):
            z.writestr(f"{folder}/{r['path']}", r["content"])
    return buf.getvalue()


async def paths_summary(pid: str, limit: int = 50) -> str:
    cur = await rows(pid)
    if not cur:
        return ""
    lines = [f"{r['path']} ({r['size']} bytes)" for r in cur[:limit]]
    more = f"\n... and {len(cur) - limit} more" if len(cur) > limit else ""
    return "CODE WORKSPACE FILES (Code tab):\n" + "\n".join(lines) + more


async def context(pid: str, budget: int = 40000) -> str:
    """Current files for Jarvis: whole files only (never cut mid-file); big ones are listed, not shown."""
    cur = await rows(pid)
    if not cur:
        return "CODE WORKSPACE: empty (create all files from scratch)."
    shown, hidden, used = [], [], 0
    for r in sorted(cur, key=lambda r: r["size"]):
        if used + len(r["content"]) <= budget:
            shown.append(f"--- {r['path']} ---\n{r['content']}")
            used += len(r["content"])
        else:
            hidden.append(f"{r['path']} ({r['size']} bytes)")
    out = "CODE WORKSPACE (current files, complete):\n" + "\n\n".join(shown)
    if hidden:
        out += "\n\nExisting files not shown here (too large for the window): " + ", ".join(hidden)
    return out


async def pull(pid: str, repo: str, ref: str | None = None) -> dict:
    """Replace the workspace with the repo's current text files."""
    base = await gh.default_branch(repo)
    sha = await gh.branch_sha(repo, ref or base)
    data = await gh.zipball(repo, sha)
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise gh.GitHubError("GitHub returned an unreadable archive")
    infos = [i for i in z.infolist() if not i.is_dir()]
    names = [i.filename.replace("\\", "/") for i in infos]
    strip = len({n.split("/")[0] for n in names}) == 1 and all("/" in n for n in names)
    found, skipped, total = [], 0, 0
    for i, n in zip(infos, names):
        rel = n.split("/", 1)[1] if strip else n
        if any(seg in SKIP_DIRS for seg in rel.split("/")):
            skipped += 1
            continue
        try:
            rel = gh.safe_path(rel)
            raw = z.open(i).read(gh.MAX_FILE_BYTES + 1)
            if len(raw) > gh.MAX_FILE_BYTES or b"\0" in raw[:2048]:
                raise gh.PolicyError("binary or too large")
            text = raw.decode()
        except (gh.PolicyError, UnicodeDecodeError):
            skipped += 1
            continue
        total += len(raw)
        if len(found) >= MAX_FILES or total > MAX_TOTAL:
            skipped += 1
            continue
        found.append((rel, text, len(raw)))
    await db.project_files.delete_many({"project_id": pid})
    for rel, text, size in found:
        await db.project_files.insert_one({"project_id": pid, "path": rel, "content": text, "size": size,
                                           "updated_at": now(), "updated_by": "github"})
    await db.project_workspace.update_one({"project_id": pid}, {"$set": {
        "deleted": [], "base_commit": sha, "last_pull_at": now()}}, upsert=True)
    return {"files": len(found), "skipped": skipped, "commit": sha[:7]}


async def push(pid: str, repo: str, message: str) -> dict:
    cur = await rows(pid)
    if not cur:
        raise gh.PolicyError("The workspace is empty: nothing to push")
    base = await gh.default_branch(repo)
    existing = await gh.tree_paths(repo, base)
    ws = await meta(pid)
    deletes = [p for p in ws.get("deleted", []) if p in existing]  # never delete what the repo doesn't have
    branch = "technova/ws-" + now().strftime("%Y%m%d-%H%M%S")
    await gh.create_branch(repo, branch, base)
    sha = await gh.commit_files(repo, branch, [(r["path"], r["content"].encode()) for r in cur],
                                message or "Update from TechNova workspace", deletes)
    pr = await gh.open_pr(repo, branch, base, "[TechNova] Workspace changes",
                          f"{len(cur)} file(s) from the TechNova Code tab, {len(deletes)} deletion(s).")
    await db.project_workspace.update_one({"project_id": pid}, {"$set": {
        "deleted": [], "last_push_url": pr["url"], "last_push_at": now()}}, upsert=True)
    return {"pr_url": pr["url"], "branch": branch, "commit": sha[:7], "files": len(cur), "deletions": len(deletes)}
