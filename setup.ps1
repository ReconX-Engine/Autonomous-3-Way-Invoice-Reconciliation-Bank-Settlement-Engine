$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Join-Path $RootDir "BACKEND"
$FrontendDir = Join-Path $RootDir "FRONTEND\New folder\recon-ui"
$EnvFile = Join-Path $BackendDir ".env"
$EnvExample = Join-Path $BackendDir ".env.example"

function New-RandomHex {
    param([int]$Bytes = 32)
    $Buffer = New-Object byte[] $Bytes
    $Rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $Rng.GetBytes($Buffer)
    $Rng.Dispose()
    return ($Buffer | ForEach-Object { $_.ToString("x2") }) -join ""
}

if (-not (Test-Path $EnvFile)) {
    $JwtSecret = New-RandomHex 32
    $PgPassword = New-RandomHex 16
    $Content = Get-Content $EnvExample -Raw
    $Content = $Content -replace "JWT_SECRET=replace-this-with-a-random-secret", "JWT_SECRET=$JwtSecret"
    $Content = $Content -replace "POSTGRES_PASSWORD=replace-this-with-a-local-database-password", "POSTGRES_PASSWORD=$PgPassword"
    $Content = $Content -replace "GOOSE_DBSTRING=.*", "GOOSE_DBSTRING=host=localhost user=invoice_app password=$PgPassword dbname=invoice_reconciliation sslmode=disable"
    $Content = $Content -replace "GMAIL_REDIRECT_URL=http://localhost:8080/email/gmail/callback", "GMAIL_REDIRECT_URL=http://localhost:8081/email/gmail/callback"
    Set-Content -Path $EnvFile -Value $Content -NoNewline
    Write-Host "Created BACKEND/.env with generated JWT_SECRET and POSTGRES_PASSWORD."
} else {
    Write-Host "BACKEND/.env already exists; keeping existing configuration."
}

Write-Host "Starting backend containers (Postgres, migrations, API)..."
Push-Location $BackendDir
try {
    docker compose up -d --build
} finally {
    Pop-Location
}

Write-Host "Installing frontend dependencies..."
Push-Location $FrontendDir
try {
    npm ci
} finally {
    Pop-Location
}

$EnvText = Get-Content $EnvFile -Raw
if ($EnvText -match "replace-with-") {
    Write-Host ""
    Write-Host "Action needed: add your team's Telegram/Gmail credentials to BACKEND/.env:" -ForegroundColor Yellow
    if ($EnvText -match "TELEGRAM_BOT_TOKEN=replace-with-") { Write-Host "  - TELEGRAM_BOT_TOKEN" -ForegroundColor Yellow }
    if ($EnvText -match "GMAIL_CLIENT_ID=replace-with-") { Write-Host "  - GMAIL_CLIENT_ID" -ForegroundColor Yellow }
    if ($EnvText -match "GMAIL_CLIENT_SECRET=replace-with-") { Write-Host "  - GMAIL_CLIENT_SECRET" -ForegroundColor Yellow }
    Write-Host "After editing BACKEND/.env, run: cd BACKEND; docker compose up -d" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Setup complete! Start the frontend with:" -ForegroundColor Green
Write-Host "  cd `"FRONTEND\New folder\recon-ui`"; npm run dev"
