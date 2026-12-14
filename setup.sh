#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT_DIR/BACKEND"
FRONTEND_DIR="$ROOT_DIR/FRONTEND/New folder/recon-ui"
ENV_FILE="$BACKEND_DIR/.env"
ENV_EXAMPLE="$BACKEND_DIR/.env.example"

if [ ! -f "$ENV_FILE" ]; then
  JWT_SECRET="$(openssl rand -hex 32)"
  PG_PASSWORD="$(openssl rand -hex 16)"
  sed \
    -e "s|JWT_SECRET=replace-this-with-a-random-secret|JWT_SECRET=$JWT_SECRET|" \
    -e "s|POSTGRES_PASSWORD=replace-this-with-a-local-database-password|POSTGRES_PASSWORD=$PG_PASSWORD|" \
    -e "s|GOOSE_DBSTRING=.*|GOOSE_DBSTRING=host=localhost user=invoice_app password=$PG_PASSWORD dbname=invoice_reconciliation sslmode=disable|" \
    -e "s|GMAIL_REDIRECT_URL=http://localhost:8080/email/gmail/callback|GMAIL_REDIRECT_URL=http://localhost:8081/email/gmail/callback|" \
    "$ENV_EXAMPLE" > "$ENV_FILE"
  echo "Created BACKEND/.env with generated JWT_SECRET and POSTGRES_PASSWORD."
else
  echo "BACKEND/.env already exists; keeping existing configuration."
fi

echo "Starting backend containers (Postgres, migrations, API)..."
(cd "$BACKEND_DIR" && docker compose up -d --build)

echo "Installing frontend dependencies..."
(cd "$FRONTEND_DIR" && npm ci)

if grep -q "replace-with-" "$ENV_FILE"; then
  echo ""
  echo "Action needed: add your team's Telegram/Gmail credentials to BACKEND/.env:"
  grep "replace-with-" "$ENV_FILE" | cut -d= -f1 | sed 's/^/  - /'
  echo "After editing BACKEND/.env, run: cd BACKEND && docker compose up -d"
fi

echo ""
echo "Setup complete! Start the frontend with:"
echo "  cd \"FRONTEND/New folder/recon-ui\" && npm run dev"
