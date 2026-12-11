"""TechNova deployment controller: a few narrow, validated actions. No shell, no arbitrary images.

  POST /build   source zip -> immutable image  technova/<slug>:<commit>
  POST /deploy  run that image on technova_apps behind Traefik, health-check it, roll back if unhealthy
Only the backend calls this (shared key, internal network, no published port).
App containers live on their own network, so they cannot reach MongoDB, Redis or the backend.
"""
import hmac
import io
import json
import os
import re
import tarfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

import docker
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field

KEY = os.environ.get("DEPLOYER_KEY", "")
if not KEY:
    raise SystemExit("DEPLOYER_KEY is required")
NET = "technova_apps"
TLS = os.environ.get("APPS_TLS", "").lower() == "true"  # HTTPS via Traefik + Let's Encrypt
MEM = os.environ.get("DEPLOY_MEMORY", "512m")
CPUS = float(os.environ.get("DEPLOY_CPUS", "0.5"))
PIDS = int(os.environ.get("DEPLOY_PIDS", "256"))
BUILD_TIMEOUT = int(os.environ.get("DEPLOY_BUILD_TIMEOUT", "900"))
HEALTH_TIMEOUT = int(os.environ.get("DEPLOY_HEALTH_TIMEOUT", "60"))
BUILD_SEM = threading.BoundedSemaphore(1)
MAX_ZIP, MAX_FILES, MAX_UNPACKED = 60_000_000, 8000, 150_000_000
SLUG = r"^[a-z0-9][a-z0-9-]{0,39}$"

app = FastAPI(title="TechNova Deployer")


def auth(k: str):
    if not hmac.compare_digest(k, KEY):
        raise HTTPException(401, "Bad key")


def zip_to_context(data: bytes) -> tuple[bytes, dict]:
    """Zip -> docker build context tar (top folder stripped, symlinks/unsafe paths dropped)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise HTTPException(400, "Not a zip file")
    infos = [i for i in z.infolist() if not i.is_dir()]
    if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
        raise HTTPException(413, "Repository too large to build")
    names = [i.filename.replace("\\", "/") for i in infos]
    strip = len({n.split("/")[0] for n in names}) == 1 and all("/" in n for n in names)
    buf, spec, has_dockerfile, total = io.BytesIO(), {}, False, 0
    with tarfile.open(fileobj=buf, mode="w") as t:
        for i, n in zip(infos, names):
            mode = (i.external_attr >> 16) & 0o177777
            rel = n.split("/", 1)[1] if strip else n
            parts = rel.split("/")
            if (mode & 0o170000) == 0o120000 or not rel or ".." in parts or "" in parts or rel.startswith("/"):
                continue
            body = z.open(i).read(MAX_UNPACKED - total + 1)
            total += len(body)
            if total > MAX_UNPACKED:
                raise HTTPException(413, "Repository too large to build")
            if rel == "Dockerfile":
                has_dockerfile = True
            if rel == ".technova.json":
                try:
                    spec = json.loads(body).get("deploy") or {}
                except (ValueError, AttributeError):
                    spec = {}
            ti = tarfile.TarInfo(rel)
            ti.size, ti.mode = len(body), 0o755 if (mode & 0o111) else 0o644
            t.addfile(ti, io.BytesIO(body))
    if not has_dockerfile:
        raise HTTPException(400, "No Dockerfile at the repository root")
    return buf.getvalue(), spec


def clean_spec(spec) -> dict:
    spec = spec if isinstance(spec, dict) else {}
    env = {k: v for k, v in (spec.get("env") or {}).items()
           if isinstance(k, str) and isinstance(v, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", k) and len(v) <= 200}
    hp = spec.get("health_path")
    return {"port": spec.get("port") if isinstance(spec.get("port"), int) and 0 < spec["port"] < 65536 else None,
            "health_path": hp if isinstance(hp, str) and re.fullmatch(r"/[A-Za-z0-9._~/?=&%-]{0,199}", hp) else "/",
            "env": dict(list(env.items())[:30]), "compat": spec.get("compat") is True}


@app.get("/health")
def health(x_deployer_key: str = Header(default="")):
    auth(x_deployer_key)
    try:
        docker.from_env().ping()
        return {"docker": True}
    except Exception:
        return {"docker": False}


@app.post("/build")
def build(source: UploadFile = File(...), slug: str = Form(...), version: str = Form(...),
          x_deployer_key: str = Header(default="")):
    auth(x_deployer_key)
    if not re.fullmatch(SLUG, slug) or not re.fullmatch(r"[0-9a-f]{7,40}", version):
        raise HTTPException(400, "Bad slug or version")
    data = source.file.read(MAX_ZIP + 1)
    if len(data) > MAX_ZIP:
        raise HTTPException(413, "Archive too large")
    context, raw_spec = zip_to_context(data)
    spec = clean_spec(raw_spec)
    tag = f"technova/{slug}:{version[:12]}"
    client = docker.from_env()
    log, deadline = [], time.time() + BUILD_TIMEOUT
    with BUILD_SEM:
        stream = client.api.build(fileobj=io.BytesIO(context), custom_context=True, tag=tag, rm=True,
                                  forcerm=True, decode=True,
                                  container_limits={"memory": 2 * 1024 ** 3, "cpushares": 512})
        failed = None
        for ev in stream:
            if ev.get("stream"):
                log.append(ev["stream"])
            if ev.get("error"):
                failed = ev["error"]
                break
            if time.time() > deadline:
                failed = "Build timed out"
                break
    tail = "".join(log)[-8000:]
    if failed:
        raise HTTPException(422, f"Build failed: {str(failed)[:300]}\n{tail[-1500:]}")
    port = spec["port"]
    if not port:
        exposed = (client.images.get(tag).attrs.get("Config") or {}).get("ExposedPorts") or {}
        ports = sorted(int(k.split("/")[0]) for k in exposed if k.endswith("/tcp"))
        port = ports[0] if ports else None
    if not port:
        raise HTTPException(422, "No port: add EXPOSE to the Dockerfile or deploy.port in .technova.json")
    return {"image": tag, "port": port, "health_path": spec["health_path"], "env": spec["env"],
            "compat": spec["compat"], "log_tail": tail}


class DeployIn(BaseModel):
    slug: str = Field(pattern=SLUG)
    env: str = Field(pattern="^(staging|production)$")
    image: str = Field(pattern=r"^technova/[a-z0-9-]+:[0-9a-f]{7,40}$")  # only images this system built
    host: str = Field(pattern=r"^[a-z0-9][a-z0-9.-]{0,119}$")
    port: int = Field(ge=1, le=65535)
    health_path: str = Field(default="/", pattern=r"^/[A-Za-z0-9._~/?=&%-]{0,199}$")
    env_vars: dict[str, str] = {}
    compat: bool = False


def wait_healthy(client, cont, name: str, port: int, path: str) -> tuple[bool, str]:
    end, last = time.time() + HEALTH_TIMEOUT, "no response"
    while time.time() < end:
        cont.reload()
        if cont.status != "running":
            return False, f"container exited ({cont.status})"
        try:
            with urllib.request.urlopen(f"http://{name}:{port}{path}", timeout=3) as r:
                if r.status < 500:
                    return True, f"HTTP {r.status}"
                last = f"HTTP {r.status}"
        except urllib.error.HTTPError as e:
            if e.code < 500:
                return True, f"HTTP {e.code}"
            last = f"HTTP {e.code}"
        except Exception as e:
            last = type(e).__name__
        time.sleep(2)
    return False, f"health check timed out ({last})"


def do_deploy(client, d: DeployIn) -> dict:
    name = f"tn-{d.slug}-{d.env}"
    olds = client.containers.list(all=True, filters={"label": [f"technova.slug={d.slug}", f"technova.env={d.env}"]})
    old = None
    for c in olds:
        if c.name == f"{name}-prev":
            c.remove(force=True)  # stale leftover
        else:
            old = c
    if old:
        if old.status == "running":
            old.stop(timeout=10)
        old.rename(f"{name}-prev")
    labels = {"technova.managed": "1", "technova.slug": d.slug, "technova.env": d.env,
              "technova.port": str(d.port), "technova.health_path": d.health_path, "technova.image": d.image,
              "traefik.enable": "true", "traefik.docker.network": NET,
              f"traefik.http.routers.{name}.rule": f"Host(`{d.host}`)",
              f"traefik.http.routers.{name}.entrypoints": "websecure" if TLS else "web",
              f"traefik.http.services.{name}.loadbalancer.server.port": str(d.port)}
    kw = dict(detach=True, name=name, network=NET, labels=labels, environment=d.env_vars,
              mem_limit=MEM, memswap_limit=MEM, nano_cpus=int(CPUS * 1e9), pids_limit=PIDS,
              security_opt=["no-new-privileges"], restart_policy={"Name": "unless-stopped"})
    if TLS:
        labels[f"traefik.http.routers.{name}.tls"] = "true"
        labels[f"traefik.http.routers.{name}.tls.certresolver"] = "le"
    if not d.compat:
        kw.update(cap_drop=["ALL"], cap_add=["NET_BIND_SERVICE"])
    try:
        new = client.containers.run(d.image, **kw)
        ok, detail = wait_healthy(client, new, name, d.port, d.health_path)
    except docker.errors.DockerException as e:
        new, ok, detail = None, False, f"start failed: {str(e)[:200]}"
    if ok:
        if old:
            old.remove(force=True)
        return {"status": "live", "container": name, "rolled_back": False, "log": f"healthy: {detail}"}
    logs = ""
    if new is not None:
        try:
            logs = new.logs(tail=40).decode(errors="replace")
        except Exception:
            pass
        try:
            new.remove(force=True)
        except Exception:
            pass
    rolled = False
    if old:
        old.rename(name)
        old.start()
        rolled = True
    return {"status": "failed", "container": name, "rolled_back": rolled,
            "log": f"unhealthy: {detail}\n{logs}"[-4000:]}


@app.post("/deploy")
def deploy(d: DeployIn, x_deployer_key: str = Header(default="")):
    auth(x_deployer_key)
    client = docker.from_env()
    try:
        client.images.get(d.image)
    except docker.errors.ImageNotFound:
        raise HTTPException(404, "Image not found on this host (was it pruned?)")
    try:
        client.networks.get(NET)
    except docker.errors.NotFound:
        client.networks.create(NET)
    return do_deploy(client, d)


def probe(name: str, port: int, path: str) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(f"http://{name}:{port}{path}", timeout=3) as r:
            return r.status < 500, f"HTTP {r.status}"
    except urllib.error.HTTPError as e:
        return e.code < 500, f"HTTP {e.code}"
    except Exception as e:
        return False, type(e).__name__


@app.get("/apps")
def apps(x_deployer_key: str = Header(default="")):
    """Every managed app container with a live health probe (used by the backend monitor)."""
    auth(x_deployer_key)
    client, out = docker.from_env(), []
    for c in client.containers.list(all=True, filters={"label": "technova.managed=1"}):
        if c.name.endswith("-prev"):
            continue
        lb = c.labels
        healthy, detail = False, c.status
        if c.status == "running":
            healthy, detail = probe(c.name, int(lb.get("technova.port", "80")), lb.get("technova.health_path", "/"))
        out.append({"container": c.name, "slug": lb.get("technova.slug"), "env": lb.get("technova.env"),
                    "image": lb.get("technova.image"), "status": c.status, "healthy": healthy, "detail": detail})
    return {"apps": out}


@app.get("/host")
def host(x_deployer_key: str = Header(default="")):
    auth(x_deployer_key)
    client = docker.from_env()
    try:
        info = client.info()
        images = client.df().get("Images") or []
        return {"docker_version": info.get("ServerVersion"), "containers_running": info.get("ContainersRunning"),
                "images": len(images), "images_mb": round(sum(i.get("Size", 0) for i in images) / 1e6)}
    except Exception as e:
        raise HTTPException(503, f"Docker error: {str(e)[:150]}")
