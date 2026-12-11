# Phase 6 update: unzip over technova-core (same paths), no new backend packages

  Expand-Archive technova-phase6.zip -DestinationPath . -Force
  # add to .env: DEPLOYER_KEY (long random), APPS_BASE_DOMAIN=localhost, APPS_HTTP_PORT=80 (or 8081 if 80 is busy)
  docker compose up --build

Quick test (sample-app/ is included):
  1. Push sample-app/ to a GitHub repo, link it to a project (GitHub tab).
  2. Deployments > Deploy to staging  -> http://<project>-staging.localhost[:port]
  3. Promote to production -> Approvals > Approve & deploy -> http://<project>.localhost[:port]
  4. Deploy again, then Rollback on a live environment.
*.localhost resolves to your PC in Chrome/Edge/Firefox. For a real domain, point a wildcard DNS record (*.yourdomain.com) at the server
and set APPS_BASE_DOMAIN. HTTPS (Cloudflare or Traefik ACME) is not configured yet, so apps are served over HTTP.

Your repo needs a Dockerfile at its root that EXPOSEs a port. Optional .technova.json:
  {"deploy": {"port": 3000, "health_path": "/health", "env": {"NODE_ENV": "production"}, "compat": false}}
compat=true keeps Docker's default capabilities (needed by images like stock nginx); default is cap_drop ALL.

Rules enforced by the server:
- Staging: repo linked; a task must have passed QA, or you deploy default-branch HEAD (marked "no QA evidence").
- Production: only promotes a LIVE staging deployment (same immutable image, no rebuild), and only after you approve.
- Rollback: re-deploys the previous successful image (must still exist on the host).
- Unhealthy release: the old version is restored automatically.

Security notes:
- deployer holds the Docker socket: internal only, no published port, backend-only via DEPLOYER_KEY.
- Deployer can only run images named technova/<slug>:<commit> that it built itself.
- Apps run on their own network (technova_apps), cannot reach MongoDB/Redis/backend; limits 512m / 0.5 CPU; no-new-privileges.
- IMPORTANT: building runs the repo's Dockerfile on the host's Docker daemon (with network). Only deploy repos you trust.
  A fully isolated build worker is the next hardening step.
