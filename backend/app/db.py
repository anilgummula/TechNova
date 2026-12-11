from motor.motor_asyncio import AsyncIOMotorClient
import redis.asyncio as aioredis
from .config import settings

client = AsyncIOMotorClient(settings.mongo_url)
db = client[settings.db_name]
redis = aioredis.from_url(settings.redis_url, decode_responses=True)


async def ensure_indexes():
    await db.users.create_index("email", unique=True)
    await db.projects.create_index([("owner_id", 1), ("slug", 1)], unique=True)
    await db.messages.create_index([("project_id", 1), ("created_at", 1)])
    await db.audit_events.create_index("created_at")
    await db.project_files.create_index([("project_id", 1), ("path", 1)], unique=True)
    await db.project_secrets.create_index([("project_id", 1), ("env", 1), ("name", 1)], unique=True)
