# Infrastructure — Stock & POS

Everything needed to run Stock & POS in Docker lives in **this folder**:
the Compose files, the `.env` templates, the Windows launchers, and the helper
scripts. The application code stays in `../backend` and `../frontend`; the
Compose files build from those folders.

- `docker-compose.yml` — the **single** stack (exactly four containers: `mj-stock-management-db`, `mj-stock-management-redis`, `mj-stock-management-api`, `mj-stock-management-frontend`). No MinIO, no RabbitMQ, no Celery workers, no standalone Telegram bot container.
- `.env.example` — development template. `.env.local.example` — local-only production template; `First Time Setup.bat` / `init-env.ps1` create the real `.env` from it with strong random secrets.
- `Start MJ.bat` / `Stop MJ.bat` — one-click daily use.
- `First Time Setup.bat` — first run (creates `.env`, builds, starts).
- `scripts/` — PowerShell helpers (see the bottom of this file).
- `nginx/` — host reverse-proxy configs; `nginx/mj.conf` is a ready-to-use HTTPS (TLS) front for production.

## 1. Local-only deployment in one minute (Windows PC)

Requirements: **Docker Desktop** installed and running. Git is optional (only
needed for the clone/upgrade step).

1. Get the code (pick one):
   - `git clone https://github.com/Kimheang-code-IT/stock_pos.git`
   - or download the ZIP and unzip it.
2. Open this `infrastructure` folder.
3. Double-click **`First Time Setup.bat`** and wait. It:
   - generates `infrastructure\.env` with strong random secrets,
   - builds the API + frontend images from source (no GHCR account needed),
   - starts PostgreSQL, Redis, API and frontend,
   - prints the administrator email and password — **save them**.
4. Double-click **`Start MJ.bat`** (or open <http://localhost>).

In the local-only mode the app binds to **`127.0.0.1:80`**, so it is reachable
from this computer only. PostgreSQL, Redis and the API are **not** published to
the host at all — they stay on the internal Docker network.

## 2. Daily use

| Action | How |
|---|---|
| Start and open the app | double-click `Start MJ.bat` |
| Stop safely | double-click `Stop MJ.bat` |
| Restart | `scripts\mj\restart-system.bat` |
| Start automatically at sign-in | `scripts\mj\install-autostart.bat` |
| Desktop shortcut | `scripts\mj\install-desktop-shortcut.bat` |
| Remove auto-start | `scripts\mj\remove-autostart.bat` |

`Start MJ.bat` waits for Docker Desktop and for `GET /health/ready`
(which checks PostgreSQL and Redis) before opening the browser, so it is safe
to double-click right after logging in.

To create the Desktop app shortcut and enable sign-in startup, run once in PowerShell:

```powershell
Set-Location 'D:\freelancer\MJ Stock Manament'
& '.\infrastructure\scripts\mj\install-desktop-shortcut.bat'
& '.\infrastructure\scripts\mj\install-autostart.bat'
```

Both launchers start Docker Desktop from its standard installation location if
needed, run `docker compose up -d` without a rebuild, wait for readiness, then
open MJ Printing in an Edge/Chrome app window (default-browser fallback).
The first installation/build must already be complete. For Docker Desktop in a
custom location, enable its own **Start Docker Desktop when you sign in** option.
Startup diagnostics are in `%TEMP%\mj-autostart.log`. To disable sign-in startup,
run `infrastructure\scripts\mj\remove-autostart.bat`; the Desktop shortcut remains.

## 3. Configuration (`infrastructure\.env`)

`init-env.ps1` fills the secrets for you. The settings you may change:

| Key | Meaning |
|---|---|
| `FRONTEND_PORT` | host port for the app (default `80`). |
| `FRONTEND_BIND` | `127.0.0.1` = this PC only (default); set a LAN IP or `0.0.0.0` for LAN access. |
| `TELEGRAM_BOT_TOKEN` | optional; leave empty to disable Telegram. |
| `DATA_DIR` | host folder for uploads + backups (default: `infrastructure/data`); set an absolute path (e.g. `D:\mj-data`) for a dedicated data drive. |
| `KEEP_VERSIONS` | verified pg_dump backups retained (default `7`). |
| `SEED_ADMIN_EMAIL` / `SEED_ADMIN_PASSWORD` | unused at startup; kept only for an explicit `python -m app.seed` run. |
| `COMPOSE_PROJECT_NAME` | defaults to `mj-stock-management`; set to `stockmanagement` only to reuse very old volumes. |

> Never commit `.env` — it contains secrets. It is already git-ignored.

### LAN access (optional)
Set `FRONTEND_BIND=0.0.0.0` (or the PC's LAN IP) in `.env`, then
`scripts\mj\restart-system.bat`. Add your frontend URL to `CORS_ORIGINS`
if you keep `ENVIRONMENT=production`.

## 4. Data, backups and reset

PostgreSQL data and Redis data live in Docker **named volumes**
(`mj-stock-management-pgdata`, `mj-stock-management-redisdata`) — they survive
`Stop MJ.bat` and image rebuilds. **Uploaded files (product/brand images,
logos) and pg_dump backups live in HOST folders** via bind mounts:

```text
data/                       # repository root (or DATA_DIR)
├── uploads/
│   ├── images/products/
│   ├── images/brands/
│   └── images/business/
└── backups/
    └── *.dump + *.json manifests
```

`DATA_DIR` in `.env` moves both folders to another location (e.g. a dedicated
data drive). The folders are created by the install/start scripts; bind mounts
use `create_host_path: false` so a wrong path fails loudly instead of
mounting nothing.

**Verified local backups (recommended).** The API writes one custom-format
`pg_dump` into `data/backups` per run (Settings → backup card → *Run now*),
verifies it with `pg_restore --list`, writes a `.json` manifest with the
SHA-256 checksum, and rotates (default keeps the newest **7**). From the host
(server/client major versions always match inside the DB container):

```powershell
.\local-backups.ps1              # backup + rotate + keep N
.\local-backups.ps1 -Verify      # verify the newest dump only
```

Restore (always **manual** — the app never overwrites a running database):
```powershell
docker compose stop mj-stock-management-api mj-stock-management-frontend
Get-Content backup.sql | docker compose exec -T mj-stock-management-db psql -U mj mj
# or, for the custom-format dumps:
type mj-backup-manual-....dump | docker compose exec -T mj-stock-management-db pg_restore -U mj -d mj --clean --if-exists
docker compose start mj-stock-management-api mj-stock-management-frontend
```

Quick plain dump (undocumented legacy path, still works):
```powershell
docker compose exec -T mj-stock-management-db pg_dump -U mj mj > backup.sql
```

**Copy a backup off this machine.** Local files do not protect against disk
failure — copy `data/backups/*.dump` (+ their `.json` manifests) to an
external USB drive / second disk / a trusted network share regularly, and keep
the rotation independent (a failed copy must never delete the primary).
Erase everything and start over (destructive):
```powershell
docker compose -f docker-compose.yml down -v
```

## 5. Upgrade

```powershell
git pull
.\scripts\install-client.ps1 -SkipGitPull   # rebuild images and restart
```
The API entrypoint runs `alembic upgrade head` on every start, so schema changes
apply automatically and existing data is preserved.

## 6. Troubleshooting

| Symptom | Fix |
|---|---|
| Browser shows a connection error | `Start MJ.bat`, wait ~1 minute, retry. |
| "Docker is not available yet" | Start **Docker Desktop** and enable *Start Docker Desktop when you sign in*. |
| Port 80 already in use | set `FRONTEND_PORT=8080` in `.env`, then restart. |
| Login fails after setup | the first administrator is created on the app's **Setup** page; no credentials are seeded. |
| API container restarts / is **unhealthy** after a fresh clone | `infrastructure\.env` is missing, so Compose fell back to development secrets and the API refused to boot in production. Run **`First Time Setup.bat`** (or `.\scripts\init-env.ps1`), then `docker compose down -v` (safe on a fresh install) and `docker compose up -d --build`. |
| `bind source path does not exist` | The host `data\uploads` / `data\backups` folders are missing. They are tracked by `.gitkeep`; run `git pull`, or create them with `New-Item -ItemType Directory -Force ..\data\uploads, ..\data\backups`. |
| Need logs | `docker compose logs -f mj-stock-management-frontend mj-stock-management-api` (run from this folder). |
| Wrong timezone/alerts | check `SCHEDULER_ENABLED` / `DAILY_SUMMARY_SCAN_HOUR` in the API settings. |

## 7. Scripts reference

| Script | Purpose |
|---|---|
| `scripts\init-env.ps1` | Create `.env` with strong random secrets. |
| `scripts\install-client.ps1` / `.sh` | Clone + build + start from source. |
| `scripts\deploy-from-registry.ps1` / `.sh` | Pull prebuilt GHCR images and start (remote prod). |
| `scripts\start-docker.ps1` / `.sh` | Start the **development** stack (`docker compose up -d --build`). |
| `scripts\prepare-production.ps1` | First-time local prep (creates `.env`, cleans caches). |
| `scripts\mj\*` | Daily-use helpers behind the `.bat` files. |

Advanced Compose usage (run from this folder, where `.env` lives):
```powershell
docker compose up -d --build        # build images and start
docker compose up -d                # start (images already built)
docker compose down                 # stop (volumes preserved)
docker compose logs -f mj-stock-management-api mj-stock-management-frontend # follow logs
docker compose config --quiet       # validate config
```

There is one Compose file — `docker-compose.yml`. It runs exactly four
containers: `mj-stock-management-db`, `mj-stock-management-redis`,
`mj-stock-management-api`, `mj-stock-management-frontend` (no MinIO, no
RabbitMQ, no Celery workers, no standalone Telegram bot container: scheduled
jobs and Telegram delivery run inside the API process). To use prebuilt
registry images instead of a local build, set `IMAGE_REGISTRY`, `IMAGE_TAG`
and `PULL_POLICY=always` in `.env`.
