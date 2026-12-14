# Autonomous 3-Way Invoice Reconciliation & Bank Settlement Engine

This repository contains a Go API, PostgreSQL database, and React/Vite frontend for invoice reconciliation.

## Features

- Sign-in with HttpOnly cookie authentication, role-protected administrator tools, and profile/password management.
- Invoice document intake by manual PDF upload and Telegram bot; incoming Telegram files are stored and listed with document records.
- Shared Gmail inbox connection through Google OAuth, with recent inbox message previews for administrators.
- Authenticated reconciliation workspace with dashboard, document search and filters, review queue, match detail, ledger, user management, and profile pages.
- Administrator OCR monitoring dashboard for queue lag, worker heartbeats, resource usage, live OCR events, and operational alerts.
- Configurable credentialed CORS for local development and explicitly allowlisted hosted frontend origins.

## Prerequisites

- Docker with Docker Compose
- Go 1.27.1 or later (for local backend development and creating users)
- Node.js 22.12 or later and npm (for the frontend)
- OpenSSL (to generate secrets)

## Environment setup

For a one-command local setup (generates `BACKEND/.env` with random secrets, starts Docker Compose, and installs frontend packages):

- **PowerShell:** `.\setup.ps1`
- **WSL / Bash:** `bash ./setup.sh`

Or configure manually: the backend Compose project reads environment variables from `BACKEND/.env`. Create it from the committed template:

### WSL / Bash

```bash
cp BACKEND/.env.example BACKEND/.env
openssl rand -hex 32
openssl rand -hex 32
```

Use the first generated value for `JWT_SECRET` and the second for `POSTGRES_PASSWORD` in `BACKEND/.env`. Both should be distinct random values. Keep `.env` private; it is ignored by Git.

### PowerShell

```powershell
Copy-Item BACKEND/.env.example BACKEND/.env
notepad BACKEND\.env
```

Generate two distinct values with an available OpenSSL installation:

```powershell
openssl rand -hex 32
openssl rand -hex 32
```

Paste one value into `JWT_SECRET` and the other into `POSTGRES_PASSWORD` in `BACKEND/.env`. Do not commit or share this file.

| Variable | Required | Purpose |
|---|---|---|
| `JWT_SECRET` | Yes | Signs API login tokens; use a random value at least 32 characters long. |
| `POSTGRES_PASSWORD` | Recommended | Sets the local database password used by PostgreSQL and the API connection. |
| `COOKIE_SECURE` | Production | Set to `true` when the API is served over HTTPS; leave `false` for local HTTP development. |
| `CORS_ALLOWED_ORIGINS` | For hosted frontends | Comma-separated exact frontend origins (scheme and host, with optional port; no path). Localhost origins are allowed by default. |
| `GOOSE_DBSTRING` | For local Go runs/tools | Local PostgreSQL connection string; set it in `BACKEND/.env` using the same password as `POSTGRES_PASSWORD`. Docker Compose supplies the API's value automatically. |
| `REDIS_ADDR` | For local Go API runs | Redis address; defaults to `localhost:6379`. Docker Compose sets it to `redis:6379`. |
| `REDIS_URL` | For local OCR service/worker runs | Redis URL; defaults to `redis://localhost:6379/0`. Docker Compose sets it to `redis://redis:6379/0`. |
| `OCR_MAX_ATTEMPTS` | Optional | Maximum worker attempts for a queued OCR job; defaults to `3`. |
| `SEED_USER_PASSWORD` | Only when creating a test user | Password input consumed by the one-off user-creation command. |
| `TELEGRAM_BOT_TOKEN` | Optional | Telegram Bot API token for incoming invoice intake. |
| `TELEGRAM_MODE` | Optional | `polling` (default, works on `localhost` without `ngrok`) or `webhook`. |
| `GMAIL_CLIENT_ID` | For Gmail authorization/testing | OAuth client ID from your Google Cloud Web application credentials. |
| `GMAIL_CLIENT_SECRET` | For Gmail authorization/testing | OAuth client secret from your Google Cloud **Web application** credentials. Keep this value private. |
| `GMAIL_TOKEN_FILE` | Optional | Path to the OAuth token JSON file; defaults to `tokens/gmail-token.json` when run from `BACKEND`. Docker Compose mounts this folder for the API. |
| `GMAIL_REDIRECT_URL` | Optional | OAuth callback URL; use `http://localhost:8081/email/gmail/callback` with Docker Compose or `http://localhost:8080/email/gmail/callback` for a locally run API. Register the exact URL used by the API in Google Cloud. |
| `GMAIL_FRONTEND_URL` | Optional | Where to return after Gmail authorization; defaults to `http://localhost:5173/`. |
| `GMAIL_POLL_INTERVAL` | Optional | How often the API checks the connected Gmail inbox for new emails and PDF attachments, for example `30s` or `1m`. Defaults to `30s`; minimum `10s`; set `0` to disable automatic syncing. |
| `VITE_API_BASE_URL` | Optional | Frontend API base URL; defaults to `http://localhost:8081` for Docker Compose. Use `http://localhost:8080` for a locally run API. |
| `OCR_DPI` | Optional | OCR render resolution; defaults to `200`. |
| `MIN_TEXT_CHARS` | Optional | Minimum extracted PDF text characters before using the embedded text layer; defaults to `40`. |
| `OCR_DET_LIMIT_SIDE` | Optional | PaddleOCR detection image limit; defaults to `960`. |

### Configure Gmail OAuth

In Google Cloud, enable the Gmail API, configure the OAuth consent screen, and create an OAuth client with the **Web application** type. Add the exact callback URI `http://localhost:8081/email/gmail/callback` for Docker Compose or `http://localhost:8080/email/gmail/callback` for a locally run API to its authorized redirect URIs. Add the client ID and secret to `BACKEND/.env` as `GMAIL_CLIENT_ID` and `GMAIL_CLIENT_SECRET`. If the consent screen is in testing mode, add the Gmail account as a test user. Keep `.env` private.

Set `GOOSE_DBSTRING` in `BACKEND/.env` to connect local Go tools to PostgreSQL. Use the same password as `POSTGRES_PASSWORD` and `host=localhost` when the database runs in Docker.

Admins connect the shared inbox from the dashboard using **Connect Gmail**. Google prompts for read-only access once; on callback, the app verifies the Gmail address, registers it as an active mailbox, saves the token, and returns to the dashboard. For Docker Compose use `http://localhost:8081/email/gmail/callback`; for `go run ./cmd` use `http://localhost:8080/email/gmail/callback`. Register the exact URI for the mode you use in Google Cloud. The Gmail account must be an approved test user if the consent screen is in testing mode.

To check an already connected mailbox, run this from the `BACKEND` directory:

```powershell
go run ./cmd/gmail-test
```

The dashboard fetches the latest 10 inbox messages for administrator accounts; use **Fetch latest emails** to refresh. The messages endpoint returns sender, subject, snippet, received date, and whether attachments exist; it does not download message bodies or attachments. Docker Compose passes OAuth settings from `BACKEND/.env` to the API and mounts the token directory so the callback can save the token. The token directory is ignored by Git.

### Automatic email intake

Once Gmail is connected, the API checks the inbox every `GMAIL_POLL_INTERVAL` (30 seconds by default) and stores new messages exactly like **Sync Inbox**: PDF attachments are saved to the inbound document store and the PDF list, and emails without a PDF are saved as text documents. The dashboard's **Gmail Extraction** card refreshes every few seconds, so an emailed invoice PDF appears without pressing any button, like Telegram intake. Already-ingested messages are skipped.

This polling needs no public URL or tunnel. The `POST /webhooks/gmail` Pub/Sub route remains available for a production deployment with a stable HTTPS domain. If the inbox is not connected yet, the API logs one `Gmail auto-sync skipped` warning and keeps retrying until Gmail is connected. Check activity with `docker compose logs -f api`.

### Configure Telegram document intake

Telegram intake stores supported PDF, JPEG, and PNG files in the same `uploads` directory used by manual uploads, records them in PostgreSQL, and enqueues them on the same Redis `ocr:jobs` stream. Telegram PDFs are linked to their PDF database record, so the worker saves their OCR result there; standalone image jobs retain their result in Redis for seven days. The bot replies with the OCR job ID. Other file types are stored as inbound documents but are not queued for OCR.

The OCR worker is not started by the default Compose stack. To process Telegram jobs after they are queued, start the OCR profile from `BACKEND` with `docker compose --profile ocr up -d --build`; without the worker, jobs remain in Redis until it starts.

By default (`TELEGRAM_MODE=polling`), the API clears any old webhook and polls Telegram directly using `getUpdates`, so it works on `localhost` without `ngrok`. If you prefer webhook mode, set `TELEGRAM_MODE=webhook` in `BACKEND/.env` and follow steps 4–5 below.

1. Create a bot with Telegram's **@BotFather** and copy its token. If a token has been exposed, revoke it with BotFather and create a replacement.
2. Set `TELEGRAM_BOT_TOKEN` in `BACKEND/.env`. Keep this file private. Restart the API whenever you change the token; the running process does not reload `.env`.
3. Start the API and OCR worker. From `BACKEND`, use `docker compose --profile ocr up -d --build` for Docker Compose (host port `8081`), or `go run ./cmd` for a local Go run (host port `8080`). When running the Go API locally, the OCR worker must also run locally with access to the same `BACKEND/uploads` directory; a container worker cannot read files written only to the host.
4. Give Telegram a public HTTPS URL for the local API. Docker Compose starts a Cloudflare Quick Tunnel (`tunnel` service) automatically with the API, so no extra terminal is needed. It forwards to `http://api:8080` inside the Docker network and uses HTTP/2, which works on networks that block QUIC/UDP. Find the current public URL with:

   ```powershell
   docker compose logs tunnel | Select-String "trycloudflare.com"
   ```

   Quick Tunnel URLs change every time the `tunnel` container restarts, so register the webhook again after a restart. A new hostname can take 15–60 seconds before Telegram can resolve it; if `setWebhook` reports `Failed to resolve host`, wait and retry. Verify `https://<tunnel-host>/health` returns `hi` before continuing. If you run the API with `go run ./cmd` instead, run `cloudflared tunnel --url http://localhost:8080` (or `ngrok http 8080`) on the same machine.
5. Register the webhook from PowerShell. Replace the placeholder with the HTTPS address the tunnel displayed:

   ```powershell
   $credential = Get-Credential -UserName "telegram" -Message "Enter the bot token as the password"
   $token = $credential.GetNetworkCredential().Password
   $webhookUrl = "https://<tunnel-host>/webhooks/telegram"
   Invoke-RestMethod -Method Post `
     -Uri ("https://api.telegram.org/bot{0}/setWebhook" -f $token) `
     -Body @{ url = $webhookUrl }
   Invoke-RestMethod `
     -Uri ("https://api.telegram.org/bot{0}/getWebhookInfo" -f $token)
   Remove-Variable token,credential
   ```

   Confirm the webhook info contains the URL you registered and no `last_error_message`. If the tunnel URL changes, register the new URL again. For production, use a stable public HTTPS domain (for example a named Cloudflare Tunnel) instead of a temporary Quick Tunnel URL.
6. Open the bot in Telegram, send `/start`, then send an invoice PDF as a document or send a photo. Check the Documents page or `GET /telegram/feed`. Duplicate Telegram message deliveries are ignored.

The webhook returns an HTTP response before file processing finishes, so an HTTP `200` from the tunnel does not guarantee that the document was stored. If a document is missing, check the API terminal for `failed to process telegram message` and confirm the API is running with the current bot token.

## Start the application with Docker

Run these commands from the repository root:

```bash
cd BACKEND
docker compose up -d --build
docker compose ps
docker compose logs -f api
```

The Compose stack starts the API, PostgreSQL, and a Cloudflare Quick Tunnel for the Telegram webhook. The API listens on container port `8080` and is exposed on host port `8081`; PostgreSQL is available on port `5432`. Database migrations are embedded in the API and run automatically before it begins serving requests.
The Compose stack starts the API, PostgreSQL, and Redis. The API listens on container port `8080` and is exposed on host port `8081`; PostgreSQL is available on port `5432`, and Redis is bound to local host port `6379`. Database migrations are embedded in the API and run automatically before it begins serving requests.

Check the API health endpoint at <http://localhost:8081/health>. Stop the services without deleting database data with:

```bash
docker compose down
```

Avoid `docker compose down -v` unless you intend to delete the database volume.

### Run the optional OCR service and queue worker

The OCR service and worker are an optional Docker Compose profile. The API publishes uploaded PDFs to Redis; the worker reads files from the shared upload volume, runs PaddleOCR, and updates the PDF record with its status and extracted result. From `BACKEND`, start both with:

```powershell
docker compose --profile ocr up -d --build api ocr-service ocr-worker
docker compose logs -f ocr-worker
```

The first startup downloads PaddleOCR models and can take several minutes. The OCR HTTP service listens locally at <http://localhost:8000>; check <http://localhost:8000/health> or open <http://localhost:8000/docs> for interactive API documentation. The port is bound to the local machine and is not exposed to the network.

Worker logs include job lifecycle events and per-page `OCR_PAGE_STARTED` / `OCR_PAGE_COMPLETED` events as PaddleOCR yields page results. Worker heartbeats, active-job state, CPU/RAM/GPU samples, and the most recent 1,000 processing events are also published to Redis for the administrator monitoring dashboard.

Administrators can open **OCR Monitoring** in the frontend sidebar. It refreshes every three seconds and reads `GET /admin/ocr/monitoring`, which requires the administrator role. Alerts appear in the dashboard when a job runs longer than 10 minutes, a worker heartbeat is older than 30 seconds, the total queue backlog reaches 20 jobs, or a worker/job failure is reported. The default CPU-based Compose profile reports GPU metrics as unavailable unless an NVIDIA runtime and `nvidia-smi` are available in the worker container. Alerts are dashboard-only.

Each `POST /pdf/submit` upload is queued automatically. The response includes the OCR job ID in the `X-OCR-Job-ID` header; poll `GET http://localhost:8000/jobs/<job_id>` until its status is `done` or `failed`. The completed result is retained in Redis for seven days, and the PDF row in the database receives its status, extracted text, structured OCR result, or error.

You can also submit a PDF or image directly to the OCR service from PowerShell:

```powershell
curl.exe -F "file=@C:\path\to\invoice.pdf" http://localhost:8000/jobs
```

This returns a job ID immediately; poll `/jobs/<job_id>` for its status and result. Submit one file per request; concurrent requests are queued separately. Add `-F "force_ocr=true"` to run OCR on every PDF page instead of using an embedded text layer. Uploads are limited to 25 MiB. Failed jobs are retried up to `OCR_MAX_ATTEMPTS`; jobs that exhaust retries are written to the Redis stream `ocr:jobs:dead`.

To process jobs concurrently, scale the worker service; each replica loads its own PaddleOCR model:

```powershell
docker compose --profile ocr up -d --scale ocr-worker=2 api ocr-service ocr-worker
```

`POST /ocr` remains a synchronous OCR endpoint. Stop the optional OCR components with `docker compose --profile ocr stop ocr-service ocr-worker`.

### Automatic API rebuilds during development

The API service watches backend files and rebuilds its image when they change. From `BACKEND`, run this in a terminal and leave it open while developing:

```bash
docker compose up --build --watch
```

Edits under `BACKEND` trigger an API rebuild and restart; `.git`, `uploads`, and Markdown files are ignored. Press `Ctrl+C` to stop the watch session. For a one-time detached start without watching, use `docker compose up -d --build` instead.

## Start the frontend

In a second terminal, from the repository root:

```bash
cd "FRONTEND/New folder/recon-ui"
npm ci
npm run dev
```

Open <http://localhost:5173>. The frontend defaults to `http://localhost:8081` for the Docker Compose API. If you run the API directly with `go run ./cmd`, create `FRONTEND/New folder/recon-ui/.env.local` with:

```env
VITE_API_BASE_URL=http://localhost:8080
```

Restart Vite after changing frontend environment variables. The API allows local loopback origins and credentialed requests. Use `http://localhost:5173` during development. For a hosted frontend, set `CORS_ALLOWED_ORIGINS` in `BACKEND/.env` to its exact origin, such as `https://recon.example.com` (without a trailing slash), then rebuild/restart the API. Separate multiple origins with commas. Do not use `*`; credentialed requests require a specific origin. For HTTPS deployments, set `COOKIE_SECURE=true` so the authentication cookie is only sent over HTTPS.

## Create a test login

Accounts are not created by the frontend registration screen. Use the backend CLI to create a test account; it hashes the password with bcrypt. Start the database first (the full Docker setup above is fine), then run these commands from WSL/Bash, starting at the repository root:

```bash
cd BACKEND
set -a
source .env
set +a
export GOOSE_DBSTRING="host=localhost user=invoice_app password=${POSTGRES_PASSWORD} dbname=invoice_reconciliation sslmode=disable"
read -r -p "Full name: " USER_NAME
read -r -p "Email: " USER_EMAIL
read -r -s -p "Test account password: " SEED_USER_PASSWORD
printf '\n'
export SEED_USER_PASSWORD
go run ./cmd/create-user -name "$USER_NAME" -email "$USER_EMAIL"
unset SEED_USER_PASSWORD GOOSE_DBSTRING JWT_SECRET POSTGRES_PASSWORD
```

Use the email and password entered above to sign in at <http://localhost:5173/login>. The login flow calls `POST /auth/login`, which returns the signed JWT and user as JSON and sets an HttpOnly authentication cookie, then fetches the current user's profile from `GET /auth/me`. The verified user is shared with components through the React auth context; the JWT is not stored in browser local or session storage. Unchecking “Keep me signed in” creates a session cookie/token; checking it makes the cookie/token valid for 30 days.

## Core API routes

| Method | Path | Access | Purpose |
|---|---|---|---|
| `GET` | `/health` | Public | Health check |
| `POST` | `/auth/login` | Public | Authenticate with email and password |
| `GET` | `/auth/me` | HttpOnly auth cookie | Return the authenticated user's profile |
| `POST` | `/auth/logout` | Public; clears auth cookie | Sign out |
| `GET` | `/email/gmail/connect` | Administrator | Start shared Gmail OAuth connection |
| `GET` | `/email/gmail/callback` | Administrator | Complete OAuth, register the mailbox, and save its token |
| `GET` | `/email/messages` | Administrator | Fetch recent messages from the registered Gmail inbox |
| `GET` | `/admin/ocr/monitoring` | Administrator | Read live OCR queue, workers, resources, events, and alerts |
| `POST` | `/webhooks/gmail` | Public webhook | Receive Gmail Pub/Sub notifications |
| `POST` | `/email/sync` | Public | Scan Gmail inbox for new PDF attachments and email messages |
| `GET` | `/email/feed` | Public | List recent email-extracted inbound documents |
| `GET` | `/email/mailbox` | Public | Return active Gmail mailbox address and status |
| `GET` | `/pdf` | Public | List PDF records |
| `GET` | `/pdf/{id}/file` | Public | View an uploaded PDF inline |
| `DELETE` | `/pdf/{id}` | Public | Delete an uploaded PDF |
| `POST` | `/pdf/submit` | Public | Upload a PDF |
| `GET` | `/inbound/{id}/file` | Public | View or download an inbound document file inline |
| `DELETE` | `/inbound/{id}` | Public | Delete an inbound document and its stored file |
| `POST` | `/webhooks/telegram` | Public | Telegram intake webhook for invoice documents |
| `GET` | `/telegram/feed` | Public | Feed of incoming documents received via Telegram |

Authentication uses an HttpOnly, SameSite=Lax cookie. The login JSON response includes the JWT as `token` alongside the `user` object. JWTs expire after 30 minutes by default or 30 days when “Keep me signed in” is selected. JavaScript cannot read the cookie; browser requests send it with credentials.

## Local development and checks

Frontend:

```bash
cd "FRONTEND/New folder/recon-ui"
npm run build
```

Backend:

```bash
cd BACKEND
go test ./...
go build -o /tmp/invoice-reconciliation-api ./cmd
```

## GitHub Actions

The `CI` workflow runs on pushes, pull requests, or manual dispatch. It runs Go vet and race-enabled tests, builds the API and migrator, applies database migrations against PostgreSQL 17, builds the backend Docker image, installs frontend dependencies from the lockfile and builds the frontend, checks OCR service Python syntax, and validates the Docker Compose configuration. The `OCR service image` workflow builds the OCR Docker image when OCR service or Compose files change, or on manual dispatch. These workflows do not require repository secrets and do not publish container images.

To run the Go API directly instead of the API container, keep PostgreSQL and Redis running, load `BACKEND/.env` into the shell, set `GOOSE_DBSTRING` to use `host=localhost` and the same `POSTGRES_PASSWORD`, set `REDIS_ADDR=localhost:6379`, then run `go run ./cmd`. The direct Go API listens on host port `8080`; Docker Compose exposes the API on host port `8081`. The OCR worker must be able to read the same `BACKEND/uploads` directory; for the simplest setup, run the API and OCR services through Docker Compose.

## Troubleshooting

- **Compose says `JWT_SECRET` is missing:** create `BACKEND/.env` from `BACKEND/.env.example` and set `JWT_SECRET`.
- **Login returns `401`:** check that the user exists, the email is correct, and the password matches the one used when creating the account.
- **Login reports a network or CORS error:** verify the API is running on host port `8081` with Docker Compose or `8080` when run directly, confirm the frontend origin is localhost or listed in `CORS_ALLOWED_ORIGINS`, and restart/rebuild the API after changing backend settings.
- **Telegram messages do not arrive:** confirm the API is running, the HTTPS tunnel targets the correct API port (`8081` for Docker Compose or `8080` for a local Go run), `/health` responds through the public URL, and `getWebhookInfo` shows the current `/webhooks/telegram` URL.
- **Telegram documents are not saved:** restart the API after changing `TELEGRAM_BOT_TOKEN`, verify the token with BotFather, and check the API terminal for `failed to process telegram message`.
- **A database table is missing:** check `docker compose logs api` for migration errors. Migrations run at API startup and do not require deleting the database volume.
# Autonomous 3-Way Invoice Reconciliation & Bank Settlement Engine

This repository contains a Go API, PostgreSQL database, and React/Vite frontend for invoice reconciliation.

## Features

- Sign-in with HttpOnly cookie authentication, role-protected administrator tools, and profile/password management.
- Invoice document intake by manual PDF upload and Telegram bot; incoming Telegram files are stored and listed with document records.
- Shared Gmail inbox connection through Google OAuth, with recent inbox message previews for administrators.
- Authenticated reconciliation workspace with dashboard, document search and filters, review queue, match detail, ledger, user management, and profile pages.
- Configurable credentialed CORS for local development and explicitly allowlisted hosted frontend origins.

## Prerequisites

- Docker with Docker Compose
- Go 1.27.1 or later (for local backend development and creating users)
- Node.js 22.12 or later and npm (for the frontend)
- OpenSSL (to generate secrets)

## Environment setup

For a one-command local setup (generates `BACKEND/.env` with random secrets, starts Docker Compose, and installs frontend packages):

- **PowerShell:** `.\setup.ps1`
- **WSL / Bash:** `bash ./setup.sh`

Or configure manually: the backend Compose project reads environment variables from `BACKEND/.env`. Create it from the committed template:

### WSL / Bash

```bash
cp BACKEND/.env.example BACKEND/.env
openssl rand -hex 32
openssl rand -hex 32
```

Use the first generated value for `JWT_SECRET` and the second for `POSTGRES_PASSWORD` in `BACKEND/.env`. Both should be distinct random values. Keep `.env` private; it is ignored by Git.

### PowerShell

```powershell
Copy-Item BACKEND/.env.example BACKEND/.env
notepad BACKEND\.env
```

Generate two distinct values with an available OpenSSL installation:

```powershell
openssl rand -hex 32
openssl rand -hex 32
```

Paste one value into `JWT_SECRET` and the other into `POSTGRES_PASSWORD` in `BACKEND/.env`. Do not commit or share this file.

| Variable | Required | Purpose |
|---|---|---|
| `JWT_SECRET` | Yes | Signs API login tokens; use a random value at least 32 characters long. |
| `POSTGRES_PASSWORD` | Recommended | Sets the local database password used by PostgreSQL and the API connection. |
| `COOKIE_SECURE` | Production | Set to `true` when the API is served over HTTPS; leave `false` for local HTTP development. |
| `CORS_ALLOWED_ORIGINS` | For hosted frontends | Comma-separated exact frontend origins (scheme and host, with optional port; no path). Localhost origins are allowed by default. |
| `GOOSE_DBSTRING` | For local Go runs/tools | Local PostgreSQL connection string; set it in `BACKEND/.env` using the same password as `POSTGRES_PASSWORD`. Docker Compose supplies the API's value automatically. |
| `REDIS_ADDR` | For local Go API runs | Redis address; defaults to `localhost:6379`. Docker Compose sets it to `redis:6379`. |
| `REDIS_URL` | For local OCR service/worker runs | Redis URL; defaults to `redis://localhost:6379/0`. Docker Compose sets it to `redis://redis:6379/0`. |
| `OCR_MAX_ATTEMPTS` | Optional | Maximum worker attempts for a queued OCR job; defaults to `3`. |
| `SEED_USER_PASSWORD` | Only when creating a test user | Password input consumed by the one-off user-creation command. |
| `TELEGRAM_BOT_TOKEN` | Optional | Telegram Bot API token for incoming invoice intake. |
| `TELEGRAM_MODE` | Optional | `polling` (default, works on `localhost` without `ngrok`) or `webhook`. |
| `GMAIL_CLIENT_ID` | For Gmail authorization/testing | OAuth client ID from your Google Cloud Web application credentials. |
| `GMAIL_CLIENT_SECRET` | For Gmail authorization/testing | OAuth client secret from your Google Cloud **Web application** credentials. Keep this value private. |
| `GMAIL_TOKEN_FILE` | Optional | Path to the OAuth token JSON file; defaults to `tokens/gmail-token.json` when run from `BACKEND`. Docker Compose mounts this folder for the API. |
| `GMAIL_REDIRECT_URL` | Optional | OAuth callback URL; use `http://localhost:8081/email/gmail/callback` with Docker Compose or `http://localhost:8080/email/gmail/callback` for a locally run API. Register the exact URL used by the API in Google Cloud. |
| `GMAIL_FRONTEND_URL` | Optional | Where to return after Gmail authorization; defaults to `http://localhost:5173/`. |
| `GMAIL_POLL_INTERVAL` | Optional | How often the API checks the connected Gmail inbox for new emails and PDF attachments, for example `30s` or `1m`. Defaults to `30s`; minimum `10s`; set `0` to disable automatic syncing. |
| `VITE_API_BASE_URL` | Optional | Frontend API base URL; defaults to `http://localhost:8081` for Docker Compose. Use `http://localhost:8080` for a locally run API. |
| `OCR_DPI` | Optional | OCR render resolution; defaults to `200`. |
| `MIN_TEXT_CHARS` | Optional | Minimum extracted PDF text characters before using the embedded text layer; defaults to `40`. |
| `OCR_DET_LIMIT_SIDE` | Optional | PaddleOCR detection image limit; defaults to `960`. |

### Configure Gmail OAuth

In Google Cloud, enable the Gmail API, configure the OAuth consent screen, and create an OAuth client with the **Web application** type. Add the exact callback URI `http://localhost:8081/email/gmail/callback` for Docker Compose or `http://localhost:8080/email/gmail/callback` for a locally run API to its authorized redirect URIs. Add the client ID and secret to `BACKEND/.env` as `GMAIL_CLIENT_ID` and `GMAIL_CLIENT_SECRET`. If the consent screen is in testing mode, add the Gmail account as a test user. Keep `.env` private.

Set `GOOSE_DBSTRING` in `BACKEND/.env` to connect local Go tools to PostgreSQL. Use the same password as `POSTGRES_PASSWORD` and `host=localhost` when the database runs in Docker.

Admins connect the shared inbox from the dashboard using **Connect Gmail**. Google prompts for read-only access once; on callback, the app verifies the Gmail address, registers it as an active mailbox, saves the token, and returns to the dashboard. For Docker Compose use `http://localhost:8081/email/gmail/callback`; for `go run ./cmd` use `http://localhost:8080/email/gmail/callback`. Register the exact URI for the mode you use in Google Cloud. The Gmail account must be an approved test user if the consent screen is in testing mode.

To check an already connected mailbox, run this from the `BACKEND` directory:

```powershell
go run ./cmd/gmail-test
```

The dashboard fetches the latest 10 inbox messages for administrator accounts; use **Fetch latest emails** to refresh. The messages endpoint returns sender, subject, snippet, received date, and whether attachments exist; it does not download message bodies or attachments. Docker Compose passes OAuth settings from `BACKEND/.env` to the API and mounts the token directory so the callback can save the token. The token directory is ignored by Git.

### Automatic email intake

Once Gmail is connected, the API checks the inbox every `GMAIL_POLL_INTERVAL` (30 seconds by default) and stores new messages exactly like **Sync Inbox**: PDF attachments are saved to the inbound document store and the PDF list, and emails without a PDF are saved as text documents. The dashboard's **Gmail Extraction** card refreshes every few seconds, so an emailed invoice PDF appears without pressing any button, like Telegram intake. Already-ingested messages are skipped.

This polling needs no public URL or tunnel. The `POST /webhooks/gmail` Pub/Sub route remains available for a production deployment with a stable HTTPS domain. If the inbox is not connected yet, the API logs one `Gmail auto-sync skipped` warning and keeps retrying until Gmail is connected. Check activity with `docker compose logs -f api`.

### Configure Telegram document intake

Telegram intake receives invoice documents and photos sent to a bot, stores them under `uploads/telegram`, and records them in PostgreSQL. PDF files are also added to the PDF document list. Intake does not itself run OCR or reconciliation.

By default (`TELEGRAM_MODE=polling`), the API clears any old webhook and polls Telegram directly using `getUpdates`, so it works on `localhost` without `ngrok`. If you prefer webhook mode, set `TELEGRAM_MODE=webhook` in `BACKEND/.env` and follow steps 4–5 below.

1. Create a bot with Telegram's **@BotFather** and copy its token. If a token has been exposed, revoke it with BotFather and create a replacement.
2. Set `TELEGRAM_BOT_TOKEN` in `BACKEND/.env`. Keep this file private. Restart the API whenever you change the token; the running process does not reload `.env`.
3. Start the API. From `BACKEND`, use `docker compose up -d --build` for Docker Compose (host port `8081`), or `go run ./cmd` for a local Go run (host port `8080`).
4. Give Telegram a public HTTPS URL for the local API. Docker Compose starts a Cloudflare Quick Tunnel (`tunnel` service) automatically with the API, so no extra terminal is needed. It forwards to `http://api:8080` inside the Docker network and uses HTTP/2, which works on networks that block QUIC/UDP. Find the current public URL with:

   ```powershell
   docker compose logs tunnel | Select-String "trycloudflare.com"
   ```

   Quick Tunnel URLs change every time the `tunnel` container restarts, so register the webhook again after a restart. A new hostname can take 15–60 seconds before Telegram can resolve it; if `setWebhook` reports `Failed to resolve host`, wait and retry. Verify `https://<tunnel-host>/health` returns `hi` before continuing. If you run the API with `go run ./cmd` instead, run `cloudflared tunnel --url http://localhost:8080` (or `ngrok http 8080`) on the same machine.
5. Register the webhook from PowerShell. Replace the placeholder with the HTTPS address the tunnel displayed:

   ```powershell
   $credential = Get-Credential -UserName "telegram" -Message "Enter the bot token as the password"
   $token = $credential.GetNetworkCredential().Password
   $webhookUrl = "https://<tunnel-host>/webhooks/telegram"
   Invoke-RestMethod -Method Post `
     -Uri ("https://api.telegram.org/bot{0}/setWebhook" -f $token) `
     -Body @{ url = $webhookUrl }
   Invoke-RestMethod `
     -Uri ("https://api.telegram.org/bot{0}/getWebhookInfo" -f $token)
   Remove-Variable token,credential
   ```

   Confirm the webhook info contains the URL you registered and no `last_error_message`. If the tunnel URL changes, register the new URL again. For production, use a stable public HTTPS domain (for example a named Cloudflare Tunnel) instead of a temporary Quick Tunnel URL.
6. Open the bot in Telegram, send `/start`, then send an invoice PDF as a document or send a photo. Check the Documents page or `GET /telegram/feed`. Duplicate Telegram message deliveries are ignored.

The webhook returns an HTTP response before file processing finishes, so an HTTP `200` from the tunnel does not guarantee that the document was stored. If a document is missing, check the API terminal for `failed to process telegram message` and confirm the API is running with the current bot token.

## Start the application with Docker

Run these commands from the repository root:

```bash
cd BACKEND
docker compose up -d --build
docker compose ps
docker compose logs -f api
```

The Compose stack starts the API, PostgreSQL, and a Cloudflare Quick Tunnel for the Telegram webhook. The API listens on container port `8080` and is exposed on host port `8081`; PostgreSQL is available on port `5432`. Database migrations are embedded in the API and run automatically before it begins serving requests.
The Compose stack starts the API, PostgreSQL, and Redis. The API listens on container port `8080` and is exposed on host port `8081`; PostgreSQL is available on port `5432`, and Redis is bound to local host port `6379`. Database migrations are embedded in the API and run automatically before it begins serving requests.

Check the API health endpoint at <http://localhost:8081/health>. Stop the services without deleting database data with:

```bash
docker compose down
```

Avoid `docker compose down -v` unless you intend to delete the database volume.

### Run the optional OCR service and queue worker

The OCR service and worker are an optional Docker Compose profile. The API publishes uploaded PDFs to Redis; the worker reads files from the shared upload volume, runs PaddleOCR, and updates the PDF record with its status and extracted result. From `BACKEND`, start both with:

```powershell
docker compose --profile ocr up -d --build api ocr-service ocr-worker
docker compose logs -f ocr-worker
```

The first startup downloads PaddleOCR models and can take several minutes. The OCR HTTP service listens locally at <http://localhost:8000>; check <http://localhost:8000/health> or open <http://localhost:8000/docs> for interactive API documentation. The port is bound to the local machine and is not exposed to the network.

Worker logs include job lifecycle events and per-page `OCR_PAGE_STARTED` / `OCR_PAGE_COMPLETED` events as PaddleOCR yields page results.

Each `POST /pdf/submit` upload is queued automatically. The response includes the OCR job ID in the `X-OCR-Job-ID` header; poll `GET http://localhost:8000/jobs/<job_id>` until its status is `done` or `failed`. The completed result is retained in Redis for seven days, and the PDF row in the database receives its status, extracted text, structured OCR result, or error.

You can also submit a PDF or image directly to the OCR service from PowerShell:

```powershell
curl.exe -F "file=@C:\path\to\invoice.pdf" http://localhost:8000/jobs
```

This returns a job ID immediately; poll `/jobs/<job_id>` for its status and result. Submit one file per request; concurrent requests are queued separately. Add `-F "force_ocr=true"` to run OCR on every PDF page instead of using an embedded text layer. Uploads are limited to 25 MiB. Failed jobs are retried up to `OCR_MAX_ATTEMPTS`; jobs that exhaust retries are written to the Redis stream `ocr:jobs:dead`.

To process jobs concurrently, scale the worker service; each replica loads its own PaddleOCR model:

```powershell
docker compose --profile ocr up -d --scale ocr-worker=2 api ocr-service ocr-worker
```

`POST /ocr` remains a synchronous OCR endpoint. For structured document classification (`PURCHASE_ORDER`, `GOODS_RECEIVED_NOTE`, `SUPPLIER_INVOICE`, `BANK_TRANSFER_SLIP`, `UNKNOWN`), header/line-item extraction, and page/bounding-box provenance (`docs/extract_contract_example.json`), use:

- `POST /extract` — upload a PDF or image to run OCR and structured extraction in one call.
- `POST /extract/from-ocr` — run structured extraction on a raw `/ocr` JSON payload.
- `POST /extract/from-blocks` — run structured extraction directly on positioned `OCRBlock` JSON.

When `ocr-worker` processes a queued PDF, it also runs this extraction pipeline automatically, saving `doc_type` and storing both raw OCR pages and `extraction` inside `pdfs.extracted_data`. Stop the optional OCR components with `docker compose --profile ocr stop ocr-service ocr-worker`.

### Automatic API rebuilds during development

The API service watches backend files and rebuilds its image when they change. From `BACKEND`, run this in a terminal and leave it open while developing:

```bash
docker compose up --build --watch
```

Edits under `BACKEND` trigger an API rebuild and restart; `.git`, `uploads`, and Markdown files are ignored. Press `Ctrl+C` to stop the watch session. For a one-time detached start without watching, use `docker compose up -d --build` instead.

## Start the frontend

In a second terminal, from the repository root:

```bash
cd "FRONTEND/New folder/recon-ui"
npm ci
npm run dev
```

Open <http://localhost:5173>. The frontend defaults to `http://localhost:8081` for the Docker Compose API. If you run the API directly with `go run ./cmd`, create `FRONTEND/New folder/recon-ui/.env.local` with:

```env
VITE_API_BASE_URL=http://localhost:8080
```

Restart Vite after changing frontend environment variables. The API allows local loopback origins and credentialed requests. Use `http://localhost:5173` during development. For a hosted frontend, set `CORS_ALLOWED_ORIGINS` in `BACKEND/.env` to its exact origin, such as `https://recon.example.com` (without a trailing slash), then rebuild/restart the API. Separate multiple origins with commas. Do not use `*`; credentialed requests require a specific origin. For HTTPS deployments, set `COOKIE_SECURE=true` so the authentication cookie is only sent over HTTPS.

## Create a test login

Accounts are not created by the frontend registration screen. Use the backend CLI to create a test account; it hashes the password with bcrypt. Start the database first (the full Docker setup above is fine), then run these commands from WSL/Bash, starting at the repository root:

```bash
cd BACKEND
set -a
source .env
set +a
export GOOSE_DBSTRING="host=localhost user=invoice_app password=${POSTGRES_PASSWORD} dbname=invoice_reconciliation sslmode=disable"
read -r -p "Full name: " USER_NAME
read -r -p "Email: " USER_EMAIL
read -r -s -p "Test account password: " SEED_USER_PASSWORD
printf '\n'
export SEED_USER_PASSWORD
go run ./cmd/create-user -name "$USER_NAME" -email "$USER_EMAIL"
unset SEED_USER_PASSWORD GOOSE_DBSTRING JWT_SECRET POSTGRES_PASSWORD
```

Use the email and password entered above to sign in at <http://localhost:5173/login>. The login flow calls `POST /auth/login`, which returns the signed JWT and user as JSON and sets an HttpOnly authentication cookie, then fetches the current user's profile from `GET /auth/me`. The verified user is shared with components through the React auth context; the JWT is not stored in browser local or session storage. Unchecking “Keep me signed in” creates a session cookie/token; checking it makes the cookie/token valid for 30 days.

## Core API routes

| Method | Path | Access | Purpose |
|---|---|---|---|
| `GET` | `/health` | Public | Health check |
| `POST` | `/auth/login` | Public | Authenticate with email and password |
| `GET` | `/auth/me` | HttpOnly auth cookie | Return the authenticated user's profile |
| `POST` | `/auth/logout` | Public; clears auth cookie | Sign out |
| `GET` | `/email/gmail/connect` | Administrator | Start shared Gmail OAuth connection |
| `GET` | `/email/gmail/callback` | Administrator | Complete OAuth, register the mailbox, and save its token |
| `GET` | `/email/messages` | Administrator | Fetch recent messages from the registered Gmail inbox |
| `POST` | `/webhooks/gmail` | Public webhook | Receive Gmail Pub/Sub notifications |
| `POST` | `/email/sync` | Public | Scan Gmail inbox for new PDF attachments and email messages |
| `GET` | `/email/feed` | Public | List recent email-extracted inbound documents |
| `GET` | `/email/mailbox` | Public | Return active Gmail mailbox address and status |
| `GET` | `/pdf` | Public | List PDF records |
| `GET` | `/pdf/{id}/file` | Public | View an uploaded PDF inline |
| `DELETE` | `/pdf/{id}` | Public | Delete an uploaded PDF |
| `POST` | `/pdf/submit` | Public | Upload a PDF |
| `GET` | `/inbound/{id}/file` | Public | View or download an inbound document file inline |
| `DELETE` | `/inbound/{id}` | Public | Delete an inbound document and its stored file |
| `POST` | `/webhooks/telegram` | Public | Telegram intake webhook for invoice documents |
| `GET` | `/telegram/feed` | Public | Feed of incoming documents received via Telegram |

Authentication uses an HttpOnly, SameSite=Lax cookie. The login JSON response includes the JWT as `token` alongside the `user` object. JWTs expire after 30 minutes by default or 30 days when “Keep me signed in” is selected. JavaScript cannot read the cookie; browser requests send it with credentials.

## Local development and checks

Frontend:

```bash
cd "FRONTEND/New folder/recon-ui"
npm run build
```

Backend:

```bash
cd BACKEND
go test ./...
go build -o /tmp/invoice-reconciliation-api ./cmd
```

## GitHub Actions

The `CI` workflow runs on pushes, pull requests, or manual dispatch. It runs Go vet and race-enabled tests, builds the API and migrator, applies database migrations against PostgreSQL 17, builds the backend Docker image, installs frontend dependencies from the lockfile and builds the frontend, checks OCR service Python syntax, and validates the Docker Compose configuration. The `OCR service image` workflow builds the OCR Docker image when OCR service or Compose files change, or on manual dispatch. These workflows do not require repository secrets and do not publish container images.

To run the Go API directly instead of the API container, keep PostgreSQL and Redis running, load `BACKEND/.env` into the shell, set `GOOSE_DBSTRING` to use `host=localhost` and the same `POSTGRES_PASSWORD`, set `REDIS_ADDR=localhost:6379`, then run `go run ./cmd`. The direct Go API listens on host port `8080`; Docker Compose exposes the API on host port `8081`. The OCR worker must be able to read the same `BACKEND/uploads` directory; for the simplest setup, run the API and OCR services through Docker Compose.

## Troubleshooting

- **Compose says `JWT_SECRET` is missing:** create `BACKEND/.env` from `BACKEND/.env.example` and set `JWT_SECRET`.
- **Login returns `401`:** check that the user exists, the email is correct, and the password matches the one used when creating the account.
- **Login reports a network or CORS error:** verify the API is running on host port `8081` with Docker Compose or `8080` when run directly, confirm the frontend origin is localhost or listed in `CORS_ALLOWED_ORIGINS`, and restart/rebuild the API after changing backend settings.
- **Telegram messages do not arrive:** confirm the API is running, the HTTPS tunnel targets the correct API port (`8081` for Docker Compose or `8080` for a local Go run), `/health` responds through the public URL, and `getWebhookInfo` shows the current `/webhooks/telegram` URL.
- **Telegram documents are not saved:** restart the API after changing `TELEGRAM_BOT_TOKEN`, verify the token with BotFather, and check the API terminal for `failed to process telegram message`.
- **A database table is missing:** check `docker compose logs api` for migration errors. Migrations run at API startup and do not require deleting the database volume.
