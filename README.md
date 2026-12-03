# TechNova Core: Phase 1 + 2

FastAPI + MongoDB + Redis backend, Next.js frontend, Docker Compose.

## Run (PowerShell)
```powershell
Copy-Item .env.example .env      # then edit JWT_SECRET
docker compose up --build
```
- Web: http://localhost:3000  (first Register = founder; further signups are closed)
- API docs: http://localhost:8000/docs

## Run without Docker (dev)
```powershell
# backend (needs local MongoDB + Redis)
cd backend; python -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:UPLOAD_DIR = "$PWD\uploads"; uvicorn app.main:app --reload
# frontend
cd ..\frontend; npm install; npm run dev
```

## Included
- Founder auth (bcrypt + JWT), signup locked after first user
- Project registry (CRUD), per-project chat with @Friday / @Jarvis / @Edith / @All tagging
- File uploads (type + size checked), audit log, configurable agent provider (GPT/Claude/Gemini)
- Agent replies are stubs: reasoning arrives in Phase 3 (LangGraph + model gateway)

## Next: Phase 3 (AI teams + model gateway)
