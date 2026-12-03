# Phase 3 update: copy these files over technova-core (same paths)

PowerShell:
  Expand-Archive technova-phase3.zip -DestinationPath . -Force   # run inside technova-core
  # add keys to .env (see .env.example), then:
  docker compose up --build

Usage in chat:
  @Friday / @Jarvis / @Edith   talk to one agent
  /task <goal>  or  @All       Friday plans -> Jarvis builds -> Edith QA (one auto-retry on fail)
Set provider + model per agent in AI Teams. Tasks tab shows criteria, findings, hand-offs.
