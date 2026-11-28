# MJ Stock Printing — Stock & POS

A stock, printing and point-of-sale management platform built for a printing
business. A modular FastAPI backend runs behind a Nuxt frontend, with PostgreSQL
and Redis, packaged for one-click deployment on Windows with Docker Compose.

> The Compose stack is called **Stock & POS**. This repository holds the MJ
> printing-business deployment of that stack.

## Stack

| Area | Technology |
| --- | --- |
| API | FastAPI, Uvicorn, Pydantic v2, pydantic-settings |
| Data | PostgreSQL (asyncpg), SQLAlchemy 2, Alembic, Redis |
| Background jobs | In-process API scheduler, coordinated through Redis |
| Auth | JWT (PyJWT), Argon2 password hashing |
| Frontend | Nuxt, Vue 3, Nuxt UI, Tailwind CSS, Pinia |
| Tables / charts | TanStack Table, Apache ECharts |
| Integrations | Telegram notifications/inquiry, OpenPyXL, FPDF2 |
| Infrastructure | Docker Compose, nginx, PowerShell / batch launchers |
| Tests | pytest, Vitest, Playwright |

## Repository layout

```text
backend/           FastAPI application (modular monolith)
frontend/          Nuxt application
infrastructure/    Compose files, .env templates, Windows launchers, nginx config
invoice.png        Sample invoice output
AGENTS.md          Agent/contributor guidance for this codebase
```

## Modules

Each business area lives under `backend/app/modules/<name>/`. Shared cross-cutting
helpers live under `backend/app/shared/`, and routers are registered from
`backend/app/api/v1/`.

`administration`, `accounting` (period controls), `auth`, `backup`,
`dashboard`, `image`, `pos`, `reports`, `setups`, `stock`

## Running it

| Script | Purpose |
| --- | --- |
| `First Time Setup.bat` | Creates `.env`, builds images and starts the stack; create the first administrator on the Setup page |
| `Start MJ.bat` | Starts the stack for daily use |
| `Stop MJ.bat` | Stops the stack |

The Compose services are `mj-stock-management-db`, `mj-stock-management-redis`,
`mj-stock-management-api` and `mj-stock-management-frontend`: exactly four
containers. Telegram polling and scheduled notifications run inside the API.
Uploads and backups use local filesystem bind mounts.

In local-only mode the app binds to `127.0.0.1:80` and the database, Redis and API
stay on the internal Docker network. `infrastructure/nginx/mj.conf` is a ready-made
HTTPS front for production.

See `infrastructure/README.md` for the full deployment guide.

Windows app shortcut and automatic sign-in startup (run once in PowerShell
from the repository root after the first build):

```powershell
& '.\infrastructure\scripts\mj\install-desktop-shortcut.bat'
& '.\infrastructure\scripts\mj\install-autostart.bat'
```

Every PDF export uses portrait A4 and the company letterhead configured in
Settings, including customer and supplier statements. Configure Telegram's bot,
recipients and event switches in Settings; daily summaries use the saved local
time and timezone. Production secrets, database backups and generated review
artifacts stay outside Git.

## Development

```bash
cd backend
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload

cd ../frontend
pnpm install
pnpm dev
```
