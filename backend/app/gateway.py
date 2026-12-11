"""Model gateway: one call signature, provider adapters behind it.

Agent logic never imports a provider SDK. Switching GPT / Claude / Gemini is a config change
(agent.provider + agent.model in MongoDB, editable in the AI Teams panel).
"""
import asyncio
from datetime import datetime, timezone
import httpx
from .config import settings
from .db import db


class GatewayError(Exception):
    status: int | None = None


TIMEOUT = httpx.Timeout(120.0, connect=10.0)
TRANSIENT = {429, 500, 502, 503, 504}
CUT = "\n\n[Output was cut off by the model's token limit.]"
_TRANSPORT = None  # tests
# used when neither the agent nor .env names a model
DEFAULT_MODELS = {"google": "gemini-3.8-flash"}


def _resolve(agent: dict) -> tuple[str, str, str]:
    provider = agent["provider"]
    keys = {"openai": settings.openai_api_key, "anthropic": settings.anthropic_api_key,
            "google": settings.google_api_key}
    models = {"openai": settings.openai_model, "anthropic": settings.anthropic_model,
              "google": settings.google_model}
    if provider not in keys:
        raise GatewayError(f"Unknown provider '{provider}'")
    chosen = agent.get("model")
    if not keys[provider]:
        # agents start out on OpenAI: use whichever provider actually has a key
        fallback = next((p for p, k in keys.items() if k), None)
        if not fallback:
            raise GatewayError("No AI API key found. Add GOOGLE_API_KEY (Gemini), OPENAI_API_KEY or "
                               "ANTHROPIC_API_KEY to .env, then run: docker compose up -d --build backend")
        provider, chosen = fallback, None  # the agent's model ID belongs to the other provider
    model = chosen or models[provider] or DEFAULT_MODELS.get(provider)
    if not model:
        raise GatewayError(f"No model set for {agent['name']} ({provider}). "
                           "Set one in AI Teams or via the *_MODEL env var.")
    return provider, model, keys[provider]


async def _openai(c, key, model, system, user, max_tokens):
    r = await c.post("https://api.openai.com/v1/chat/completions",
                     headers={"Authorization": f"Bearer {key}"},
                     json={"model": model, "max_completion_tokens": max_tokens,
                           "messages": [{"role": "system", "content": system},
                                        {"role": "user", "content": user}]})
    _check(r, "openai")
    d = r.json()
    u = d.get("usage", {})
    ch = d["choices"][0]
    text = (ch["message"]["content"] or "") + (CUT if ch.get("finish_reason") == "length" else "")
    return text, u.get("prompt_tokens", 0), u.get("completion_tokens", 0)


async def _anthropic(c, key, model, system, user, max_tokens):
    r = await c.post("https://api.anthropic.com/v1/messages",
                     headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                     json={"model": model, "max_tokens": max_tokens, "system": system,
                           "messages": [{"role": "user", "content": user}]})
    _check(r, "anthropic")
    d = r.json()
    text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
    u = d.get("usage", {})
    if d.get("stop_reason") == "max_tokens":
        text += CUT
    return text, u.get("input_tokens", 0), u.get("output_tokens", 0)


async def _google(c, key, model, system, user, max_tokens):
    r = await c.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                     headers={"x-goog-api-key": key},
                     json={"systemInstruction": {"parts": [{"text": system}]},
                           "contents": [{"role": "user", "parts": [{"text": user}]}],
                           "generationConfig": {"maxOutputTokens": max_tokens * 2}})  # x2: thinking tokens count against this
    _check(r, "google")
    d = r.json()
    cand = (d.get("candidates") or [{}])[0]
    parts = cand.get("content", {}).get("parts", [])
    u = d.get("usageMetadata", {})
    text = "".join(p.get("text", "") for p in parts) + (CUT if cand.get("finishReason") == "MAX_TOKENS" else "")
    return text, u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0)


def _check(r: httpx.Response, provider: str):
    if r.status_code >= 400:
        err = GatewayError(f"{provider} returned {r.status_code}: {r.text[:300]}")
        err.status = r.status_code
        raise err


ADAPTERS = {"openai": _openai, "anthropic": _anthropic, "google": _google}


async def complete(agent: dict, system: str, user: str, project_id: str,
                   task_id: str | None = None, max_tokens: int = 3000) -> str:
    provider, model, key = _resolve(agent)
    if settings.daily_token_cap:
        day = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        used = sum([u["input_tokens"] + u["output_tokens"]
                    async for u in db.api_usage.find({"created_at": {"$gte": day}})])
        if used >= settings.daily_token_cap:
            raise GatewayError(f"Daily token cap reached ({used:,}/{settings.daily_token_cap:,}). "
                               "Raise DAILY_TOKEN_CAP in .env or wait until tomorrow (UTC).")
    for attempt in range(3):  # retry overloaded/rate-limited providers (e.g. Gemini 503) with backoff
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, transport=_TRANSPORT) as c:
                text, tin, tout = await ADAPTERS[provider](c, key, model, system, user, max_tokens)
            break
        except httpx.HTTPError as e:
            if attempt == 2:
                raise GatewayError(f"{provider} request failed after 3 tries: {type(e).__name__}")
        except GatewayError as e:
            if e.status not in TRANSIENT or attempt == 2:
                raise
        await asyncio.sleep(2 if attempt == 0 else 6)
    await db.api_usage.insert_one({
        "project_id": project_id, "task_id": task_id, "agent": agent["key"],
        "provider": provider, "model": model, "input_tokens": tin, "output_tokens": tout,
        "created_at": datetime.now(timezone.utc)})
    return text
