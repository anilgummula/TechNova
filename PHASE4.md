# Phase 4 update: unzip over technova-core (same paths), no new packages

  Expand-Archive technova-phase4.zip -DestinationPath . -Force
  # add GITHUB_TOKEN (and optional GITHUB_ORG) to .env, then:
  docker compose up --build

Token: GitHub > Settings > Developer settings > Fine-grained tokens.
Repo permissions: Contents (RW), Pull requests (RW), Metadata (R); add Administration (RW) only if TechNova should create repos.
