# Phase 6b (Monitor): unzip over technova-core (same paths), no new packages

  Expand-Archive technova-phase6b.zip -DestinationPath . -Force
  # optional in .env: DAILY_TOKEN_CAP=200000, INCIDENT_WEBHOOK_URL=<slack/discord webhook>
  docker compose up --build

New sidebar tabs:
- Infrastructure: MongoDB/Redis/runner/deployer/GitHub status, AI key presence (never the keys), Docker host + image size,
  every running app with a live health probe, open incidents + history. Auto-refreshes every 30s.
- Logs & Usage: tokens per agent/model, per day, today vs daily cap; audit log of every action you took.

Behaviour:
- Backend probes all LIVE deployments every 60s (MONITOR_INTERVAL). 3 failed checks in a row open an incident;
  it resolves itself when the app is healthy again. Optional webhook gets INCIDENT / RESOLVED messages.
- DAILY_TOKEN_CAP stops every AI call once today's input+output tokens reach the cap (UTC day), with a clear message in chat.
