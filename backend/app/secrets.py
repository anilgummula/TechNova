"""Per-project, per-environment secrets: encrypted at rest (Fernet), write-only through the API.

Decrypted values exist only inside run_deployment, in memory, on the way to the deployer.
They are never returned by any endpoint, never put in agent prompts, and are masked in logs.
"""
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from .config import settings
from .db import db


class SecretsError(Exception):
    pass


def _fernet() -> MultiFernet:
    keys = [k.strip() for k in settings.secrets_key.split(",") if k.strip()]
    if not keys:
        raise SecretsError("SECRETS_KEY is not set. Generate one (see .env.example), add it to .env and restart.")
    try:
        return MultiFernet([Fernet(k) for k in keys])
    except (ValueError, TypeError):
        raise SecretsError("SECRETS_KEY is not a valid Fernet key.")


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise SecretsError("Could not decrypt a stored secret: SECRETS_KEY changed or was lost.")


async def load(project_id: str, env: str) -> dict[str, str]:
    rows = [r async for r in db.project_secrets.find({"project_id": project_id, "env": env})]
    return {r["name"]: decrypt(r["value_enc"]) for r in rows} if rows else {}


def mask(text: str, secrets: dict[str, str]) -> str:
    for v in secrets.values():
        if len(v) >= 4:
            text = text.replace(v, "***")
    return text
