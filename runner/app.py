"""TechNova test runner: isolated, short-lived Docker sandboxes for QA.

Only the backend talks to this service (shared key, internal network, no published port).
Flow per run: unpack source zip in memory -> secret scan -> create locked-down container ->
copy source in -> setup step (network ON: install deps) -> disconnect network -> test step (network OFF)
-> collect report -> destroy container. The GitHub token never enters a container.
"""
import hmac
import io
import json
import os
import re
import tarfile
import threading
import time
import zipfile

import docker
from fastapi import FastAPI, File, Header, HTTPException, UploadFile

KEY = os.environ.get("RUNNER_KEY", "")
if not KEY:
    raise SystemExit("RUNNER_KEY is required")
MEM = os.environ.get("RUNNER_MEMORY", "1g")
CPUS = float(os.environ.get("RUNNER_CPUS", "1"))
PIDS = int(os.environ.get("RUNNER_PIDS", "256"))
SETUP_TIMEOUT = int(os.environ.get("RUNNER_SETUP_TIMEOUT", "420"))
TEST_TIMEOUT = int(os.environ.get("RUNNER_TEST_TIMEOUT", "300"))
SEM = threading.BoundedSemaphore(int(os.environ.get("RUNNER_MAX_CONCURRENT", "1")))
MAX_ZIP, MAX_FILES, MAX_UNPACKED = 60_000_000, 8000, 100_000_000
LOG_CAP, LOG_TAIL = 200_000, 20_000
UID = 1000

STACKS = {
    "node": {
        "image": "node:20-slim",
        "setup": "npm ci --no-audit --no-fund || npm install --no-audit --no-fund",
        "test": "if node -e \"process.exit((require('./package.json').scripts||{}).test?0:3)\"; "
                "then CI=true npm test; else exit 3; fi",
        "no_tests": [3], "net_in_test": False},
    "python": {
        "image": "python:3.12-slim",
        "setup": "python -m venv .venv && . .venv/bin/activate && pip install -q --no-cache-dir pytest && "
                 "if [ -f requirements.txt ]; then pip install -q --no-cache-dir -r requirements.txt; fi",
        "test": ". .venv/bin/activate && python -m pytest -q --maxfail=5 -p no:cacheprovider",
        "no_tests": [5], "net_in_test": False},
    "static": {
        "image": "node:20-slim",
        "setup": "true",
        "test": "node .technova_check.js",
        "no_tests": [], "net_in_test": False},
    "java": {  # Maven resolves test plugins lazily, so it keeps network during tests
        "image": "maven:3.9-eclipse-temurin-21",
        "setup": "mvn -B -q -Dmaven.repo.local=/work/.m2 -DskipTests test",
        "test": "mvn -B -Dmaven.repo.local=/work/.m2 test",
        "no_tests": [], "net_in_test": True},
}

# Static sites (index.html, no package.json etc.): a real completeness + syntax check, no dependencies.
STATIC_CHECK_JS = r"""
const fs = require('fs'), path = require('path'), vm = require('vm');
const problems = []; let n = 0;
function walk(d) {
  for (const f of fs.readdirSync(d, { withFileTypes: true })) {
    if (['node_modules', '.git', '.venv'].includes(f.name)) continue;
    const p = path.join(d, f.name);
    if (f.isDirectory()) walk(p); else if (/\.html?$/i.test(f.name)) check(p);
  }
}
function check(p) {
  n++;
  const t = fs.readFileSync(p, 'utf8'), rel = path.relative('.', p);
  if (!/<!doctype html/i.test(t)) problems.push(rel + ': missing <!DOCTYPE html>');
  if (!/<\/body>/i.test(t)) problems.push(rel + ': missing </body>');
  if (!/<\/html>\s*$/i.test(t.trim())) problems.push(rel + ': does not end with </html> (file looks cut off)');
  const re = /<script\b([^>]*)>([\s\S]*?)<\/script>/gi; let m;
  while ((m = re.exec(t))) {
    const attrs = m[1], type = (attrs.match(/type\s*=\s*["']?([^"'\s>]+)/i) || [])[1];
    if (/\bsrc\s*=/i.test(attrs)) continue;
    if (type && !/^(text|application)\/javascript$/i.test(type)) continue;
    try { new vm.Script(m[2]); } catch (e) { problems.push(rel + ': JavaScript syntax error: ' + e.message); }
  }
  for (const c of t.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)) {
    const o = (c[1].match(/\{/g) || []).length, k = (c[1].match(/\}/g) || []).length;
    if (o !== k) problems.push(rel + ': CSS braces unbalanced (' + o + ' { vs ' + k + ' })');
  }
}
walk('.');
if (!n) problems.push('no .html files found');
console.log('static check: ' + n + ' html file(s)');
if (problems.length) { console.log(problems.join('\n')); process.exit(1); }
console.log('OK: complete HTML, valid inline JavaScript, balanced CSS');
"""

SECRET_PATTERNS = [
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,}")),
    ("Slack token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("API key (sk-)", re.compile(r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{24,}")),
    ("hard-coded credential", re.compile(
        r"""(?i:api[_-]?key|secret|token|passw(?:or)?d)\s*[:=]\s*['"][A-Za-z0-9/+_\-]{16,}['"]""")),
]
MASK = re.compile("|".join(p.pattern for _, p in SECRET_PATTERNS))
SKIP_SCAN = ("node_modules/", ".git/", ".venv/", "package-lock.json", "yarn.lock", "pnpm-lock.yaml")

app = FastAPI(title="TechNova Runner")


def mask(text: str) -> str:
    return MASK.sub("***", text)


def read_zip(data: bytes) -> dict[str, tuple[bytes, int]]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise HTTPException(400, "Not a zip file")
    infos = [i for i in z.infolist() if not i.is_dir()]
    if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
        raise HTTPException(413, "Repository too large to test")
    names = [i.filename.replace("\\", "/") for i in infos]
    strip = len({n.split("/")[0] for n in names}) == 1 and all("/" in n for n in names)
    files, total = {}, 0
    for i, n in zip(infos, names):
        mode = (i.external_attr >> 16) & 0o177777
        if (mode & 0o170000) == 0o120000:  # symlink: skip
            continue
        rel = n.split("/", 1)[1] if strip else n
        parts = rel.split("/")
        if not rel or rel.startswith("/") or ".." in parts or "" in parts:
            continue
        data_i = z.open(i).read(MAX_UNPACKED - total + 1)
        total += len(data_i)
        if total > MAX_UNPACKED:
            raise HTTPException(413, "Repository too large to test")
        files[rel] = (data_i, 0o755 if (mode & 0o111) else 0o644)
    return files


def to_tar(files: dict[str, tuple[bytes, int]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        dirs = {"work"}
        for p in files:
            parts = p.split("/")[:-1]
            for k in range(1, len(parts) + 1):
                dirs.add("work/" + "/".join(parts[:k]))
        for d in sorted(dirs):
            ti = tarfile.TarInfo(d)
            ti.type, ti.mode, ti.uid, ti.gid = tarfile.DIRTYPE, 0o755, UID, UID
            t.addfile(ti)
        for p, (data, mode) in files.items():
            ti = tarfile.TarInfo("work/" + p)
            ti.size, ti.mode, ti.uid, ti.gid = len(data), mode, UID, UID
            t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def scan(files) -> list[dict]:
    out = []
    for p, (data, _) in files.items():
        base = p.rsplit("/", 1)[-1]
        if base.startswith(".env") and not base.endswith((".example", ".sample", ".template")):
            out.append({"file": p, "line": 0, "kind": "committed .env file"})
            continue
        if p.startswith(SKIP_SCAN) or any(s in p for s in SKIP_SCAN) or len(data) > 1_000_000 or b"\0" in data[:2048]:
            continue
        for n, line in enumerate(data.decode(errors="ignore").splitlines(), 1):
            for kind, rx in SECRET_PATTERNS:
                if rx.search(line):
                    out.append({"file": p, "line": n, "kind": kind})
                    break
        if len(out) > 50:
            break
    return out  # never includes the secret value itself


def run_exec(client, cont, cmd: str, timeout: int):
    ex = client.api.exec_create(cont.id, ["sh", "-c", cmd], user=f"{UID}:{UID}", workdir="/work")
    killed = {"v": False}

    def kill():
        killed["v"] = True
        try:
            cont.kill()
        except Exception:
            pass

    timer = threading.Timer(timeout, kill)
    timer.start()
    buf, t0 = bytearray(), time.time()
    try:
        for chunk in client.api.exec_start(ex["Id"], stream=True):
            buf += chunk
            if len(buf) > LOG_CAP:
                del buf[:len(buf) - LOG_CAP]
    finally:
        timer.cancel()
    code = None if killed["v"] else client.api.exec_inspect(ex["Id"]).get("ExitCode")
    return code, bytes(buf).decode(errors="replace"), round(time.time() - t0, 1), killed["v"]


def execute(client, stack: str, setup: str, test: str, tar: bytes) -> dict:
    cfg = STACKS[stack]
    try:
        client.images.get(cfg["image"])
    except docker.errors.ImageNotFound:
        client.images.pull(cfg["image"])
    cont = client.containers.create(
        cfg["image"], command=["tail", "-f", "/dev/null"], user=f"{UID}:{UID}", working_dir="/work",
        environment={"HOME": "/work/.home", "npm_config_cache": "/work/.npm", "CI": "true",
                     "PIP_DISABLE_PIP_VERSION_CHECK": "1"},
        mem_limit=MEM, memswap_limit=MEM, nano_cpus=int(CPUS * 1e9), pids_limit=PIDS,
        cap_drop=["ALL"], security_opt=["no-new-privileges"],
        tmpfs={"/tmp": "size=256m"}, network_mode="bridge", labels={"technova": "sandbox"})
    res = {"image": cfg["image"], "setup": None, "test": None}
    log = ""
    try:
        cont.put_archive("/", tar)
        cont.start()
        code, out, secs, killed = run_exec(client, cont, setup, SETUP_TIMEOUT)
        log += f"=== setup ===\n{out}\n"
        res["setup"] = {"exit": code, "seconds": secs}
        if killed:
            res["status"] = "timeout"
        elif code != 0:
            res["status"] = "setup_failed"
        else:
            if not cfg["net_in_test"]:
                client.api.disconnect_container_from_network(cont.id, "bridge")
            code, out, secs, killed = run_exec(client, cont, test, TEST_TIMEOUT)
            log += f"=== tests ===\n{out}\n"
            res["test"] = {"exit": code, "seconds": secs}
            if killed:
                res["status"] = "timeout"
            elif code == 0:
                res["status"] = "passed"
            elif code in cfg["no_tests"]:
                res["status"] = "no_tests"
            else:
                res["status"] = "failed"
    finally:
        try:
            cont.remove(force=True)
        except Exception:
            pass
    res["log_tail"] = mask(log)[-LOG_TAIL:]
    return res


@app.get("/health")
def health(x_runner_key: str = Header(default="")):
    if not hmac.compare_digest(x_runner_key, KEY):
        raise HTTPException(401, "Bad key")
    try:
        docker.from_env().ping()
        return {"docker": True}
    except Exception:
        return {"docker": False}


@app.post("/run")
def run(source: UploadFile = File(...), x_runner_key: str = Header(default="")):
    if not hmac.compare_digest(x_runner_key, KEY):
        raise HTTPException(401, "Bad key")
    data = source.file.read(MAX_ZIP + 1)
    if len(data) > MAX_ZIP:
        raise HTTPException(413, "Archive too large")
    files = read_zip(data)
    spec = {}
    if ".technova.json" in files:
        try:
            spec = json.loads(files[".technova.json"][0])
        except ValueError:
            spec = {}
    names = set(files)
    stack = spec.get("stack") if spec.get("stack") in STACKS else (
        "node" if "package.json" in names else
        "python" if names & {"requirements.txt", "pyproject.toml", "setup.py"} else
        "java" if "pom.xml" in names else
        "static" if "index.html" in names else None)
    started = time.time()
    findings = scan(files)
    if not stack:
        return {"status": "unsupported", "stack": None, "security": findings, "log_tail": "",
                "duration": 0, "note": "No package.json, requirements.txt/pyproject.toml or pom.xml at repo root"}
    if stack == "static":
        files[".technova_check.js"] = (STATIC_CHECK_JS.encode(), 0o644)
    setup = str(spec.get("setup") or STACKS[stack]["setup"])[:600]
    test = str(spec.get("test") or STACKS[stack]["test"])[:600]
    try:
        client = docker.from_env()
        with SEM:
            res = execute(client, stack, setup, test, to_tar(files))
    except docker.errors.DockerException as e:
        raise HTTPException(503, f"Docker error: {str(e)[:200]}")
    res.update(stack=stack, security=findings, duration=round(time.time() - started, 1))
    return res
