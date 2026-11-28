# 08 — Local Docker Deployment, Bind-Mounted Storage, Backups, Security and Printing

## Deployment architecture

2026-11-28 Telegram update: the existing API background tasks now also run the bot's inbound polling (/start, /link and existing read-only inquiries), guarded by a renewable Redis single-poller lease. No Telegram container is added. Polling follows the master enable switch and saved/env token, detects configuration changes and shuts down with the API. It starts with the API background scheduler when SCHEDULER_ENABLED=true and TELEGRAM_BOT_MODE=polling. The daily summary's time is read from Settings (HH:mm + Localization timezone); the old DAILY_SUMMARY_SCAN_HOUR env field is compatibility-only. Do not launch a second independent bot for the same token. Tests capture send calls and never contact real Telegram recipients.

**Exactly four containers** in Docker Compose: **frontend (Nuxt)**, **api
(FastAPI)**, **db (PostgreSQL)**, **redis**. There is **no MinIO** (and no
S3-compatible server): product/brand images, logos and uploaded documents live
in a **host folder through bind mounts**, and PostgreSQL backups are local
`pg_dump` files in a second host folder. Scheduled jobs (daily summary,
backups) run inside the API process — no Celery, no extra worker container.
Navigation groups: Dashboard, POS, Inventory, Sales Report, Purchase Report,
Delivery, Finance, Master Data, Administration (docs/01).

Host folders (Docker bind mounts, long-form syntax, `create_host_path: false`):

```text
data/                        # repository root (or DATA_DIR in .env)
├── uploads/                 # LOCAL_STORAGE_DIR -> /srv/data/uploads
│   └── images/products|brands|business/<yyyy>/<mm>/
└── backups/                 # LOCAL_BACKUP_DIR  -> /srv/data/backups
    ├── mj-backup-*.dump     # custom-format pg_dump archives
    └── mj-backup-*.json     # manifest sidecars (sha256, size, trigger)
```

`DATA_DIR` accepts an absolute Windows path for a dedicated data drive. The
folders must exist before `docker compose up` (install/start scripts create
them; a missing folder fails loudly instead of mounting nothing). The legacy
`mediadata`/`backupdata`/`miniodata` volumes remain in place and are NOT
deleted automatically.

## Performance and reliability

- Production frontend build, not dev hot reload; **single uvicorn worker**
  (scheduler single-owner by construction); PostgreSQL with a modest pool.
- Health/readiness endpoints and Compose health checks (30–60 s intervals);
  json-file logging rotation (10 MB × 3) on every service; restart policies
  `unless-stopped`.
- Redis stays for scheduler locks, login rate limits, Telegram codes and
  session denial lists. No authoritative financial/inventory data in Redis.
- The in-process backup scheduler polls once per minute and takes a Redis
  lock (`mj:scheduler:backup`) so multiple API processes cannot double-run.
- db (55432) and redis (56379) host ports are loopback-only; the frontend is
  `127.0.0.1` unless `FRONTEND_BIND` is set for LAN access.

## PostgreSQL backup specification (IMPLEMENTED)

`POST /api/v1/backups/run` (manual) and the in-process scheduler:

1. `pg_dump --format=custom` into a temp file on the destination filesystem.
2. Exit status checked; failure removes the temp file and reports clearly.
3. `pg_restore --list` verification of the archive.
4. SHA-256 checksum.
5. **Atomic publish** (`os.replace`) to the final name — no partial dumps
   under the final filename.
6. A `.json` manifest sidecar (file, sha256, size, trigger, timestamp).
7. Retention **only after** the new backup succeeds; default keeps the newest
   **7** dumps (Settings → Backup → *Backups to keep*, or `KEEP_VERSIONS`
   deployment override).
8. Result recorded in the `backup` settings group (no metadata tables).

Restore is **never automatic**: verification restores into an isolated
database; the documented operator procedure uses `pg_restore --clean` against
a stopped API. **Copy `data/backups` to an external drive periodically** —
same-disk backups are not disaster recovery; rotation stays independent of the
external copy.

## Security

- Authentication and FastAPI RBAC enforced server-side on every action and
  exported document. Uploaded media downloads are public read (`<img>` cannot
  attach a bearer token); **uploads and deletions are authenticated**
  (delete requires `product.update`).
- Local LAN is **not** equivalent to trusted users. Authenticated sessions,
  secure password storage, permission boundaries, rate limits on login and
  finance actions, and logging are required.
- DB/Redis credentials in `.env` (never committed); no MinIO credentials exist
  anymore. File storage validates extensions, size and object keys; directory
  traversal is impossible (keys resolved inside the storage root).
- Audit payment reversal, invoice corrections, period close/reopen and config changes; no secrets or full sensitive payloads in logs.
- No raw SQL dynamic interpolation; use safe queries and DB transactions.
  Backup scripts validate paths and command arguments.

## Printing operations

A4 Khmer/English official PDF produced from the shared invoice HTML; frontend
download and browser print preview; test Chrome/Edge on business machines and
Khmer font embedding (bundled Hanuman fonts). Handle printer offline/retry by
letting users reprint saved invoices. No automatic direct-to-printer service
until separately approved. Configure margin/page breaks for long invoices, and
verify numbers are never recalculated using client UI data.

## Operations acceptance

- `docker compose` starts exactly the four approved services; persistent data
  survives stop/restart (named volumes + host bind mounts).
- Multi-user LAN navigation works while db/redis ports stay loopback-only.
- Redis loss degrades caching gracefully, not correctness of checkout.
- Scheduled backup produces a verifiable archive in `data/backups`; restore
  tested in an isolated DB; offline second copy possible.
- MinIO references inventoried and removed; no broken imports, jobs or env vars.


## Finance, Delivery and Archive operations (NEW REQUIREMENTS)

- The future Delivery/Archive functionality runs within the same four containers and PostgreSQL database; no new scheduler, broker, payment server, MinIO, Redis-ledger or background worker is required. There is **no GL/journal subsystem** (removed 2026-11, see docs/05).
- Closed-period enforcement, expense/return/reversal flows and archiving use DB transactions with proper locks, permission checks, audit and rate limits for risky actions.
- Archives are not backups. Soft deletion only changes availability; periodic `pg_dump` still includes archived records, permissions, delivered documents and audit references. An irreversible purge cannot be undone unless a separate backup restore is authorized.
- Retain `data/uploads` proof-of-delivery attachments (if implemented) with safe keys, upload permissions and protected reads for private images; never make private delivery evidence publicly enumerable.
- Test same-device failure and recovery: backup retention and external offline copies; financial GL/AR/AP/stock reconciliation before and after isolated restore. The scheduler must not double-run on multiple workers.
- Account setup/feature visibility settings persist in PostgreSQL and are cache-invalidated safely. Do not cache stale mapping/account activation as authoritative posting decisions.
