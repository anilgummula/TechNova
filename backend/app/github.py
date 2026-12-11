"""GitHub adapter: a small allow-list of narrow actions. Agents never get raw API or shell access.

Allowed: create/link repo, read tree + key files, create branch, commit files, open PR,
read PR diff, merge PR (founder only, via the API route). Nothing else.
"""
import asyncio
import base64
import re
import httpx
from .config import settings


class GitHubError(Exception):
    pass


class PolicyError(Exception):
    pass


_TRANSPORT = None  # tests inject httpx.MockTransport
MAX_FILES = 15
MAX_FILE_BYTES = 200_000
KEY_FILES = ("README.md", "package.json", "requirements.txt", "pyproject.toml", "pom.xml", "docker-compose.yml")


def configured() -> bool:
    return bool(settings.github_token)


def _client() -> httpx.AsyncClient:
    if not settings.github_token:
        raise GitHubError("GITHUB_TOKEN is not set. Add it to .env and restart.")
    return httpx.AsyncClient(
        base_url="https://api.github.com", timeout=30, transport=_TRANSPORT,
        headers={"Authorization": f"Bearer {settings.github_token}",
                 "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})


async def _req(method: str, path: str, allow: tuple = (), **kw) -> httpx.Response:
    try:
        async with _client() as c:
            r = await c.request(method, path, **kw)
    except httpx.HTTPError as e:
        raise GitHubError(f"GitHub request failed: {type(e).__name__}")
    if r.status_code >= 300 and r.status_code not in allow:
        try:
            d = r.json()
            msg = d.get("message", r.text[:200])
            why = "; ".join(e["message"] for e in d.get("errors", []) if isinstance(e, dict) and e.get("message"))
            if why:
                msg += f" ({why})"
        except Exception:
            msg = r.text[:200]
        raise GitHubError(f"GitHub {r.status_code}: {msg}")
    return r


# ---------- policy ----------
def safe_path(p) -> str:
    if not isinstance(p, str):
        raise PolicyError("Path must be a string")
    p = p.replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    parts = p.split("/")
    if (not p or p.startswith("/") or len(p) > 200 or any(x in ("", "..") for x in parts)
            or any(ord(ch) < 32 for ch in p)):
        raise PolicyError(f"Unsafe path: {p[:60]!r}")
    if parts[0] in (".git", ".github"):
        raise PolicyError(f"Agents may not modify {parts[0]}/: {p}")
    if parts[-1].startswith(".env"):
        raise PolicyError(f"Refusing to commit env/secret file: {p}")
    return p


def validate_changes(files) -> list[tuple[str, bytes]]:
    if not isinstance(files, list) or not files:
        raise PolicyError("No files in the change set")
    if len(files) > MAX_FILES:
        raise PolicyError(f"Too many files ({len(files)} > {MAX_FILES})")
    out = {}
    for f in files:
        if not isinstance(f, dict) or not isinstance(f.get("content"), str):
            raise PolicyError("Each file needs a path and string content")
        data = f["content"].encode()
        if len(data) > MAX_FILE_BYTES:
            raise PolicyError(f"File too large: {str(f.get('path'))[:60]}")
        out[safe_path(f.get("path"))] = data
    return list(out.items())


def parse_repo(s: str) -> str:
    m = re.search(r"(?:github\.com[/:])?([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", (s or "").strip())
    if not m:
        raise GitHubError("Use owner/repo or a github.com URL")
    return f"{m.group(1)}/{m.group(2)}"


# ---------- repos ----------
async def me() -> str:
    return (await _req("GET", "/user")).json()["login"]


async def create_repo(name: str, private: bool, description: str = "") -> dict:
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", name):
        raise GitHubError("Repo name: letters, digits, . _ - only")
    path = f"/orgs/{settings.github_org}/repos" if settings.github_org else "/user/repos"
    try:
        r = await _req("POST", path, json={"name": name, "private": private, "auto_init": True,
                                           "description": " ".join(description.split())[:300]})
    except GitHubError as e:
        if str(e).startswith(("GitHub 403", "GitHub 404")):
            raise GitHubError(f"{e}. GITHUB_TOKEN may not be allowed to create repos: a fine-grained token needs "
                              "Repository access 'All repositories' and Administration: Read and write.")
        raise
    return r.json()


async def get_repo(full: str) -> dict:
    return (await _req("GET", f"/repos/{full}")).json()


async def default_branch(full: str) -> str:
    return (await get_repo(full))["default_branch"]


async def branches(full: str) -> list[str]:
    r = await _req("GET", f"/repos/{full}/branches", params={"per_page": 30})
    return [b["name"] for b in r.json()]


async def open_prs(full: str) -> list[dict]:
    r = await _req("GET", f"/repos/{full}/pulls", params={"state": "open", "per_page": 20})
    return [{"number": p["number"], "title": p["title"], "url": p["html_url"], "head": p["head"]["ref"]}
            for p in r.json()]


# ---------- branches, commits, PRs ----------
async def branch_sha(full: str, branch: str) -> str:
    r = await _req("GET", f"/repos/{full}/git/ref/heads/{branch}", allow=(404, 409))
    if r.status_code in (404, 409):
        raise GitHubError(f"Branch '{branch}' not found or repo has no commits")
    return r.json()["object"]["sha"]


async def create_branch(full: str, name: str, base: str) -> None:
    sha = await branch_sha(full, base)
    await _req("POST", f"/repos/{full}/git/refs", allow=(422,),
               json={"ref": f"refs/heads/{name}", "sha": sha})  # 422 = already exists, fine


async def commit_files(full: str, branch: str, files: list[tuple[str, bytes]], message: str,
                       deletes: list[str] | None = None) -> str:
    """One atomic commit via the git data API (blobs -> tree -> commit -> ref)."""
    head = await branch_sha(full, branch)
    base_tree = (await _req("GET", f"/repos/{full}/git/commits/{head}")).json()["tree"]["sha"]
    sem = asyncio.Semaphore(5)

    async def blob(path: str, data: bytes) -> dict:
        async with sem:
            r = await _req("POST", f"/repos/{full}/git/blobs",
                           json={"content": base64.b64encode(data).decode(), "encoding": "base64"})
        return {"path": path, "mode": "100644", "type": "blob", "sha": r.json()["sha"]}

    entries = await asyncio.gather(*(blob(p, d) for p, d in files))
    entries = list(entries) + [{"path": p, "mode": "100644", "type": "blob", "sha": None} for p in (deletes or [])]
    tree = (await _req("POST", f"/repos/{full}/git/trees",
                       json={"base_tree": base_tree, "tree": entries})).json()["sha"]
    commit = (await _req("POST", f"/repos/{full}/git/commits",
                         json={"message": message[:500], "tree": tree, "parents": [head]})).json()["sha"]
    await _req("PATCH", f"/repos/{full}/git/refs/heads/{branch}", json={"sha": commit})
    return commit


async def open_pr(full: str, head: str, base: str, title: str, body: str) -> dict:
    r = await _req("POST", f"/repos/{full}/pulls", allow=(422,),
                   json={"title": title[:200], "head": head, "base": base, "body": body[:4000]})
    if r.status_code == 422:
        owner = full.split("/")[0]
        ex = await _req("GET", f"/repos/{full}/pulls", params={"head": f"{owner}:{head}", "state": "open"})
        if ex.json():
            p = ex.json()[0]
            return {"number": p["number"], "url": p["html_url"]}
        raise GitHubError("Could not open PR (no changes between branch and base?)")
    p = r.json()
    return {"number": p["number"], "url": p["html_url"]}


async def pr_files(full: str, number: int) -> list[dict]:
    r = await _req("GET", f"/repos/{full}/pulls/{number}/files", params={"per_page": 50})
    return [{"filename": f["filename"], "status": f["status"], "patch": f.get("patch", "")} for f in r.json()]


async def merge_pr(full: str, number: int) -> str:
    r = await _req("PUT", f"/repos/{full}/pulls/{number}/merge", json={"merge_method": "squash"})
    return r.json().get("sha", "")


# ---------- reading ----------
async def get_text(full: str, path: str, ref: str, limit: int = 6000) -> str:
    r = await _req("GET", f"/repos/{full}/contents/{path}", params={"ref": ref}, allow=(404,))
    if r.status_code == 404:
        return ""
    d = r.json()
    if isinstance(d, list) or "content" not in d:
        return ""
    return base64.b64decode(d["content"]).decode(errors="replace")[:limit]


async def repo_context(full: str, ref: str) -> str:
    r = await _req("GET", f"/repos/{full}/git/trees/{ref}", params={"recursive": "1"})
    paths = [t["path"] for t in r.json().get("tree", [])
             if t["type"] == "blob" and not t["path"].startswith(("node_modules/", ".git/"))][:200]
    out = ["REPO FILE TREE:\n" + "\n".join(paths)]
    for k in KEY_FILES:
        if k in paths:
            out.append(f"--- {k} ---\n{await get_text(full, k, ref)}")
    return "\n\n".join(out)


async def zipball(full: str, ref: str, limit: int = 50_000_000) -> bytes:
    try:
        async with _client() as c:
            r = await c.get(f"/repos/{full}/zipball/{ref}", follow_redirects=True)
    except httpx.HTTPError as e:
        raise GitHubError(f"GitHub request failed: {type(e).__name__}")
    if r.status_code >= 300:
        raise GitHubError(f"GitHub {r.status_code} while downloading source")
    if len(r.content) > limit:
        raise GitHubError("Repository archive too large to test (>50MB)")
    return r.content


async def tree_paths(full: str, ref: str) -> set[str]:
    r = await _req("GET", f"/repos/{full}/git/trees/{ref}", params={"recursive": "1"})
    return {t["path"] for t in r.json().get("tree", []) if t["type"] == "blob"}
