import os
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from ..config import settings
from ..db import db
from ..security import current_user, audit
from .chat import own_project

router = APIRouter(prefix="/projects/{pid}/files", tags=["files"])
ALLOWED = {".zip", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".txt", ".md", ".json", ".py",
           ".js", ".ts", ".tsx", ".jsx", ".java", ".html", ".css", ".yml", ".yaml", ".pdf"}


@router.get("")
async def list_files(pid: str, user=Depends(current_user)):
    await own_project(pid, user)
    return [{"id": str(f["_id"]), "name": f["name"], "size": f["size"],
             "created_at": f["created_at"]} async for f in db.files.find({"project_id": pid})]


@router.post("", status_code=201)
async def upload(pid: str, file: UploadFile, user=Depends(current_user)):
    await own_project(pid, user)
    name = os.path.basename(file.filename or "upload")
    if os.path.splitext(name)[1].lower() not in ALLOWED:
        raise HTTPException(400, "File type not allowed")
    limit = settings.max_upload_mb * 1024 * 1024
    stored = f"{uuid.uuid4().hex}"
    folder = os.path.join(settings.upload_dir, pid)
    os.makedirs(folder, exist_ok=True)
    size = 0
    path = os.path.join(folder, stored)
    with open(path, "wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                out.close()
                os.remove(path)
                raise HTTPException(413, "File too large")
            out.write(chunk)
    doc = {"project_id": pid, "name": name, "stored": stored, "size": size,
           "created_at": datetime.now(timezone.utc)}
    res = await db.files.insert_one(doc)
    await audit(str(user["_id"]), "file.upload", pid, {"name": name, "size": size})
    return {"id": str(res.inserted_id), "name": name, "size": size}
