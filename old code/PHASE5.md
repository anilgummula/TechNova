# Phase 5 update: unzip over technova-core (same paths), no new backend packages

  Expand-Archive technova-phase5.zip -DestinationPath . -Force
  # set RUNNER_KEY in .env (long random string; see .env.example), then:
  docker compose up --build

Needs Docker Desktop running. First test run pulls the stack image (node:20-slim, python:3.12-slim or maven), so it is slow once.

Repo override (optional): put .technova.json at the repo root:
  {"stack": "python", "setup": "pip install -r requirements.txt", "test": "pytest -q"}
Stacks: node, python, java. Without it the stack is detected from package.json / requirements.txt|pyproject.toml / pom.xml.

Security notes:
- The runner service holds the Docker socket. It has no published port; only the backend can reach it, using RUNNER_KEY.
- Sandbox: non-root user, all capabilities dropped, no-new-privileges, memory/CPU/PID limits, timeouts, destroyed after every run.
- Network is ON for the setup step (install deps) and OFF for the test step (Java/Maven keeps it, because Maven loads plugins lazily).
- The GitHub token never enters a container.
