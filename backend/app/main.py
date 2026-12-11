import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from .github import GitHubError, PolicyError
from .deploy import DeployError, fail_interrupted
from . import monitor
from .secrets import SecretsError
from .config import settings
from .db import db, ensure_indexes
from .agents import DEFAULT_AGENTS
from .routers import auth, projects, chat, agents_router, files, tasks, github_router, qa_router, deploy_router, ops_router, secrets_router, code_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.environment == "production" and (
            settings.jwt_secret == "dev-secret-change-me" or len(settings.jwt_secret) < 32):
        raise RuntimeError("Refusing to start in production: set JWT_SECRET to a random string of 32+ characters")
    await ensure_indexes()
    await fail_interrupted()
    for a in DEFAULT_AGENTS:
        await db.agents.update_one({"key": a["key"]}, {"$setOnInsert": a}, upsert=True)
    watcher = asyncio.create_task(monitor.loop())
    yield
    watcher.cancel()


app = FastAPI(title="TechNova Core API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
    allow_methods=["*"], allow_headers=["*"],
)

for r in (auth.router, projects.router, chat.router, agents_router.router, files.router, tasks.router, github_router.router, qa_router.router, deploy_router.router, ops_router.router, secrets_router.router, code_router.router):
    app.include_router(r, prefix="/api")


@app.exception_handler(GitHubError)
async def github_error(_, e: GitHubError):
    return JSONResponse({"detail": str(e)}, status_code=502)


@app.exception_handler(DeployError)
async def deploy_error(_, e: DeployError):
    return JSONResponse({"detail": str(e)}, status_code=400)


@app.exception_handler(SecretsError)
async def secrets_error(_, e: SecretsError):
    return JSONResponse({"detail": str(e)}, status_code=400)


@app.exception_handler(PolicyError)
async def policy_error(_, e: PolicyError):
    return JSONResponse({"detail": str(e)}, status_code=400)


@app.get("/api/health")
async def health():
    return {"status": "ok"}
