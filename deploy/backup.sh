#!/usr/bin/env bash
# Daily backup of MongoDB + uploaded files. Run from anywhere:  bash /opt/technova/deploy/backup.sh
# Keeps 7 days locally. COPY THE FILES OFF THE SERVER too (the VPS disk is not a backup of itself).
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
DEST="${BACKUP_DIR:-$HOME/backups}"
STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$DEST" && chmod 700 "$DEST"

docker compose -f docker-compose.prod.yml exec -T mongo mongodump \
  --username "$MONGO_USER" --password "$MONGO_PASSWORD" --authenticationDatabase admin \
  --archive --gzip > "$DEST/mongo-$STAMP.archive.gz"
docker run --rm -v technova_uploads_prod:/data:ro -v "$DEST":/out alpine \
  tar czf "/out/uploads-$STAMP.tar.gz" -C /data .

chmod 600 "$DEST"/*-"$STAMP"*
find "$DEST" -name 'mongo-*.archive.gz' -mtime +7 -delete
find "$DEST" -name 'uploads-*.tar.gz' -mtime +7 -delete
echo "Backup written to $DEST (stamp $STAMP)"
echo "NOT included: .env and SECRETS_KEY. Keep those in a password manager."
