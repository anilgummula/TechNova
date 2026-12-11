# TechNova: AI-managed software platform

Friday (manager), Jarvis (developer) and Edith (QA) build projects for you. You approve merges and deployments.
Stack: Next.js + FastAPI + MongoDB + Redis, all in Docker.

## Run it locally (Windows, Docker Desktop)

1. Install and start **Docker Desktop**.
2. In PowerShell, inside this folder:
   ```powershell
   Copy-Item .env.example .env
   notepad .env        # add ONE AI key (OPENAI_API_KEY, ANTHROPIC_API_KEY or GOOGLE_API_KEY)
   docker compose up --build
   ```
   The first build takes a few minutes. Wait until the logs settle.
3. Open **http://localhost:3000**, click Register (the first account becomes the owner; signup then closes).
4. **AI Teams** tab: for Friday, Jarvis and Edith pick the provider whose key you added and type its **Model ID**.
5. **Infrastructure** tab: services should be green (GitHub and runner details come in later steps).

### Running on a remote server (not your own PC)
Open the UI at `http://<server-ip-or-name>:3000`. The UI finds the API on the same server (port 8000) by itself.
Allow ports 3000 and 8000 (and 8081 for deployed apps) in the server firewall. For deployed apps set
`APPS_BASE_DOMAIN=<server-ip>.nip.io` in `.env` (e.g. `192.168.1.50.nip.io`), because `*.localhost` only works on the same machine.
For internet use, follow DEPLOY_VPS.md (HTTPS) instead of opening ports.

### Ports (8080 is NOT used)
| What | Default | Change in `.env` |
|---|---|---|
| Web UI | 3000 | `FRONTEND_PORT` |
| API + docs (`/docs`) | 8000 | `BACKEND_PORT` |
| Deployed apps (via Traefik) | 8081 | `APPS_HTTP_PORT` |

After changing a port: `docker compose up -d --build`. Deployed apps open at
`http://<project>-staging.localhost:8081` and `http://<project>.localhost:8081`.
Apps you deploy listen on a port *inside their own container* (the samples use 8090); that never touches your PC's ports.

## First project, step by step
1. **Projects** tab: create a project.
2. **Chat**: `/task Create a Dr. Doom themed live clock in a single index.html`
   Friday plans, Jarvis writes the files, Edith reviews them (and a sandbox checks them). Only `/task` starts the pipeline;
   `@Friday`, `@Jarvis`, `@Edith` or `@All` just talk.
3. **Code** tab: your files and folders. View, edit (Ctrl+S), create, delete, download as zip.
4. **GitHub** (optional but recommended): add `GITHUB_TOKEN` to `.env` (fine-grained token: Contents RW + Pull requests RW),
   create an empty repo on GitHub **with a README**, then in the GitHub tab choose *Link existing repo*.
   Now `/task` also commits to a branch and opens a pull request, and the Code tab can **Pull from GitHub** / **Push to GitHub (PR)**.
5. **Tasks** tab: **Approve & merge** a QA-passed task. **Deployments** tab: deploy to staging, promote to production,
   approve in **Approvals**. Deployable projects need a `Dockerfile` that EXPOSEs a port (Jarvis adds one for sites/apps).
   Try the included `sample-app/` first.

## Secrets for deployed apps
```powershell
docker compose run --rm --no-deps backend python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```
Put the output in `.env` as `SECRETS_KEY=...` (back it up), restart, then use the **Secrets** tab. Values are encrypted and write-only.

## Everyday commands
```powershell
docker compose up -d                 # start in background
docker compose logs backend --tail 50   # also: frontend, runner, deployer, traefik
docker compose up -d --build         # after changing code or .env
docker compose down                  # stop (keeps your data)
docker compose down -v               # stop AND DELETE all data (database, uploads)
docker compose exec -it backend python -m app.reset_password    # forgot your password
```

## Put it on a server (HTTPS)
See **DEPLOY_VPS.md** (uses `docker-compose.prod.yml`, `.env.production.example`, `deploy/vps-setup.sh`, `deploy/backup.sh`).

## Folder map
`backend/` FastAPI app (agents, GitHub, workspace, deployments, monitoring) · `frontend/` Next.js UI ·
`runner/` QA sandbox controller · `deployer/` build and deploy controller · `sample-app/` test app · `deploy/` server scripts

## Good to know
- Everything was tested with mocks and an in-memory database, not yet against live OpenAI/Claude/Gemini, GitHub or your Docker.
  Expect small first-run fixes; send the exact error text (`docker compose logs <service> --tail 50`).
- `runner` and `deployer` hold the Docker socket and run repository code on your machine: only connect repos you trust.
- Code workspace: text files only, 200 KB per file, 200 files, 2 MB total.

## Troubleshooting
| Symptom | Fix |
|---|---|
| "port is already allocated" | Change that port in `.env` (see table), then `docker compose up -d` |
| Login page loads but requests fail | `docker compose logs backend --tail 50`; check `BACKEND_PORT` matches the browser URL and rebuild the frontend |
| Chat says "No API key" | Add the key to `.env`, then `docker compose up -d --build backend` |
| "No model set" | AI Teams tab: type the Model ID for each agent |
| GitHub errors | Infrastructure tab shows the token status; the repo needs at least one commit (tick "Add a README") |
| Deploy: "Deployer not configured" | Check `DEPLOYER_KEY` is set in `.env` and `docker compose logs deployer --tail 50` |
