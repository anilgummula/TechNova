from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from pymongo.errors import DuplicateKeyError
from ..config import settings
from ..db import db
from ..security import hash_password, verify_password, make_token, current_user, audit

router = APIRouter(prefix="/auth", tags=["auth"])


class Creds(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


@router.post("/register")
async def register(body: Creds):
    if settings.founder_only and await db.users.count_documents({}) > 0:
        raise HTTPException(403, "Registration closed")
    doc = {"email": body.email.lower(), "password": hash_password(body.password),
           "role": "founder", "created_at": datetime.now(timezone.utc)}
    try:
        res = await db.users.insert_one(doc)
    except DuplicateKeyError:
        raise HTTPException(409, "Email already registered")
    uid = str(res.inserted_id)
    await audit(uid, "user.register")
    return {"token": make_token(uid), "email": doc["email"]}


@router.post("/login")
async def login(body: Creds):
    user = await db.users.find_one({"email": body.email.lower()})
    if not user or not verify_password(body.password, user["password"]):
        raise HTTPException(401, "Invalid credentials")
    await audit(str(user["_id"]), "user.login")
    return {"token": make_token(str(user["_id"])), "email": user["email"]}


@router.get("/me")
async def me(user=Depends(current_user)):
    return {"id": str(user["_id"]), "email": user["email"], "role": user["role"]}
