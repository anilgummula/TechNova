# Phase 6c (Secrets store): unzip over technova-core (same paths)

  Expand-Archive technova-phase6c.zip -DestinationPath . -Force

1) Generate an encryption key (needs the new backend image, so build first):
     docker compose build backend
     docker compose run --rm backend python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
2) Put it in .env:   SECRETS_KEY=<that key>      (BACK IT UP somewhere safe: lost key = lost secrets)
3) docker compose up --build

Use: Secrets tab > pick environment, NAME, value > Save. Redeploy the environment for the app to receive it.

Rules:
- Stored encrypted (Fernet). Listing returns names + timestamps only; values can be replaced or deleted, never read back.
- Scoped per project AND per environment (staging and production hold different values).
- Decrypted only in memory during a deployment; never stored on the deployment record, never in agent prompts,
  masked in deployment logs. Names: UPPER_SNAKE_CASE; PATH/HOME/LD_PRELOAD etc. and TECHNOVA_* are blocked.
- Secrets override same-named non-secret env from .technova.json.
- Rollback re-deploys the old image with the CURRENT secrets (secrets are not versioned).
- Key rotation: SECRETS_KEY=<newkey>,<oldkey>. New writes use the first key; both decrypt.
