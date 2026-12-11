# Deploying TechNova on a VPS (Hostinger KVM 2 or KVM 4, Ubuntu 24.04)

Result: https://technova.yourdomain.com (UI + API on one domain), your deployed apps at
https://<project>.apps.yourdomain.com and https://<project>-staging.apps.yourdomain.com, all with auto-renewing certificates.

## 0. Before you start
- A domain you control, and access to its DNS.
- Pick **Ubuntu 24.04** as the VPS OS (a plain one, or Hostinger's "Ubuntu 24.04 with Docker" template).
- TechNova is single-founder: the first account you register becomes the owner and signup then closes.

## 1. DNS (at your domain registrar / Cloudflare)
Add two A records pointing to the VPS IP:
| Name | Type | Value |
|---|---|---|
| technova | A | <VPS IP> |
| *.apps | A | <VPS IP> |

If you use Cloudflare, set BOTH records to **DNS only (grey cloud)**. Cloudflare's free certificates do not cover
two-level wildcards like *.apps.yourdomain.com, and TechNova gets its own certificates from Let's Encrypt.
Wait a few minutes, then check from your PC:  `nslookup technova.yourdomain.com`

## 2. Prepare the server (once)
From your Windows PowerShell:
```powershell
scp deploy/vps-setup.sh root@<VPS-IP>:/root/
ssh root@<VPS-IP>
```
On the server:
```bash
bash /root/vps-setup.sh technova
```
It installs Docker, creates user `technova`, opens only ports 22/80/443, adds fail2ban, log rotation and swap.
Then do what it prints: confirm `ssh technova@<VPS-IP>` works from a new terminal, and only then disable root/password login.

## 3. Upload the project
From your PC (inside the folder that contains technova-core; do not include node_modules or .next):
```powershell
Compress-Archive -Path technova-core\* -DestinationPath technova-core.zip -Force
scp technova-core.zip technova@<VPS-IP>:/tmp/
```
On the server (as `technova`):
```bash
cd /opt/technova && unzip -o /tmp/technova-core.zip
```

## 4. Configure
```bash
cd /opt/technova
cp .env.production.example .env
nano .env
```
Fill in domains, ACME_EMAIL and the secrets. Generate each random value with `openssl rand -hex 24`
(MONGO_PASSWORD, REDIS_PASSWORD, RUNNER_KEY, DEPLOYER_KEY) and `openssl rand -hex 32` (JWT_SECRET).
The backend refuses to start in production with a short or default JWT_SECRET.

Recommended: first test with Let's Encrypt's staging CA (uncomment LE_CASERVER). Browsers will warn about the test
certificate, which is expected. Remove the line and rebuild once everything works.

## 5. Start
```bash
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml run --rm --no-deps backend python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```
Put that key into `.env` as SECRETS_KEY, SAVE IT in a password manager, then:
```bash
docker compose -f docker-compose.prod.yml up -d
```
Open https://technova.yourdomain.com, register, then check the **Infrastructure** tab: every service should be green.
Add your AI keys and GITHUB_TOKEN to `.env` (see the earlier GitHub token steps), then `up -d` again.

## 6. Backups (do this on day one)
```bash
crontab -e
# add this line: daily at 03:15
15 3 * * * bash /opt/technova/deploy/backup.sh >> /home/technova/backup.log 2>&1
```
Backups land in ~/backups (7 days kept). Copy them off the server regularly, e.g. from your PC:
`scp technova@<VPS-IP>:backups/* .\technova-backups\`. Hostinger's weekly snapshot is a bonus, not your only copy.
Restore Mongo:
```bash
set -a; . ./.env; set +a
docker compose -f docker-compose.prod.yml exec -T mongo mongorestore --username "$MONGO_USER" --password "$MONGO_PASSWORD" --authenticationDatabase admin --archive --gzip --drop < ~/backups/mongo-YYYYMMDD-HHMMSS.archive.gz
```
Keep `.env` (especially SECRETS_KEY) in a password manager: it is NOT in the backups on purpose.

## 7. Updating TechNova
Upload the new files over /opt/technova (same as step 3), then:
```bash
cd /opt/technova && docker compose -f docker-compose.prod.yml up -d --build
```
Weekly housekeeping (safe; keeps release images that rollback needs):
```bash
docker builder prune -f --filter "until=168h" && docker image prune -f
```
Never run `docker image prune -a` or `docker system prune -a`: it deletes your deployed release images.

## 8. What is protected
- Only 22/80/443 are open; MongoDB, Redis, backend, runner and deployer are not reachable from the internet.
- HTTPS everywhere, HTTP redirects to HTTPS, HSTS and basic security headers.
- Login/register limited to 20 requests per minute per client IP.
- MongoDB and Redis require passwords. Secrets are encrypted at rest.

## 9. Known limits (be aware)
- runner and deployer hold the Docker socket on this server; building and testing runs repo code on it.
  Only connect repositories you trust.
- Deployed apps share the server's resources with TechNova. KVM 4 is comfortable for several small apps.
- Single server: no high availability. Backups are your safety net.

## Troubleshooting
| Symptom | Likely cause / fix |
|---|---|
| Browser says "not secure" / certificate error | DNS not pointing at the VPS yet, ports 80/443 blocked, or you left LE_CASERVER on staging. `docker compose -f docker-compose.prod.yml logs traefik --tail 50` |
| 404 from Traefik | Domain in .env does not match the URL you opened |
| 502 / bad gateway | Backend/frontend still starting or crashed: `logs backend --tail 50` |
| Backend exits at startup | JWT_SECRET missing or under 32 chars, or MONGO_PASSWORD empty |
| Deployed app URL has no certificate | `*.apps` DNS record missing, or Cloudflare proxy (orange cloud) is on |
| Can't log in after changing MONGO_PASSWORD | The DB was created with the old password. Either restore the old value or recreate the volume (deletes data) |
