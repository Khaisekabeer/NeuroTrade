# PowerShell startup script for NeuroTrade-1 on Windows
# Run from project root: .\start.ps1

$ErrorActionPreference = "Stop"
$ROOT = $PSScriptRoot

Write-Host ""
Write-Host "======================================================" -ForegroundColor Cyan
Write-Host "   NeuroTrade-1 -- Windows Startup Script" -ForegroundColor Cyan
Write-Host "======================================================" -ForegroundColor Cyan
Write-Host ""

# 1. Check .env files
$backendEnv = Join-Path $ROOT "backend\.env"
if (-not (Test-Path $backendEnv)) {
    Write-Host "[SETUP] Creating backend\.env from template..." -ForegroundColor Yellow
    Copy-Item (Join-Path $ROOT "backend\.env.example") $backendEnv
    Write-Host "[SETUP] Created backend\.env" -ForegroundColor Green
}

$frontendEnv = Join-Path $ROOT "frontend\.env"
if (-not (Test-Path $frontendEnv)) {
    Write-Host "[SETUP] Creating frontend\.env from template..." -ForegroundColor Yellow
    Copy-Item (Join-Path $ROOT "frontend\.env.example") $frontendEnv
    Write-Host "[SETUP] Created frontend\.env" -ForegroundColor Green
}

# 2. Check Ollama
Write-Host ""
Write-Host "[CHECK] Checking Ollama..." -ForegroundColor Cyan
try {
    $ollamaStatus = Invoke-WebRequest -Uri "http://localhost:11434/api/tags" -TimeoutSec 2 -ErrorAction Stop
    Write-Host "[CHECK] Ollama is already running on port 11434." -ForegroundColor Green
} catch {
    Write-Host "[CHECK] Ollama service not responding. Attempting to start it..." -ForegroundColor Yellow
    try {
        Start-Process "ollama" -ArgumentList "serve" -WindowStyle Hidden
        Start-Sleep -Seconds 3
        Invoke-WebRequest -Uri "http://localhost:11434/api/tags" -TimeoutSec 2 -ErrorAction Stop | Out-Null
        Write-Host "[CHECK] Successfully started Ollama on port 11434." -ForegroundColor Green
    } catch {
        Write-Host "[CHECK] Could not start Ollama automatically. Ensure it is installed to use local AI." -ForegroundColor Red
    }
}

# 3. Check Prisma DB (frontend)
Write-Host ""
Write-Host "[DB] Initializing Prisma database..." -ForegroundColor Cyan
Set-Location (Join-Path $ROOT "frontend")
try {
    & npx prisma generate
    & npx prisma db push --accept-data-loss
    Write-Host "[DB] Prisma database ready." -ForegroundColor Green
} catch {
    Write-Host "[DB] Warning: Prisma initialization warning - $_" -ForegroundColor Yellow
} finally {
    Set-Location $ROOT
}

# 4. Start Python backend
Write-Host ""
Write-Host "[BACKEND] Starting Python FastAPI server on port 8000..." -ForegroundColor Cyan
$backendDir = Join-Path $ROOT "backend"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$backendDir'; python server.py" -WindowStyle Normal
Start-Sleep -Seconds 3

# 5. Start Next.js frontend
Write-Host ""
Write-Host "[FRONTEND] Starting Next.js dashboard on port 3000..." -ForegroundColor Cyan
$frontendDir = Join-Path $ROOT "frontend"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$frontendDir'; npm run dev" -WindowStyle Normal
Start-Sleep -Seconds 3

# 6. Auto-start Backend Engine
Write-Host ""
Write-Host "[ENGINE] Auto-starting the trading engine..." -ForegroundColor Cyan
try {
    Invoke-RestMethod -Uri "http://localhost:8000/api/engine/start" -Method Post -ErrorAction Stop | Out-Null
    Write-Host "[ENGINE] Engine auto-start triggered successfully." -ForegroundColor Green
} catch {
    Write-Host "[ENGINE] Warning: Could not auto-start the engine. You can start it from the dashboard." -ForegroundColor Yellow
}

# 7. Done
Write-Host ""
Write-Host "======================================================" -ForegroundColor Green
Write-Host "   NeuroTrade-1 is starting up!" -ForegroundColor Green
Write-Host "======================================================" -ForegroundColor Green
Write-Host ""
Write-Host "   Dashboard : http://localhost:3000" -ForegroundColor White
Write-Host "   Backend   : http://localhost:8000" -ForegroundColor White
Write-Host "   API Docs  : http://localhost:8000/docs" -ForegroundColor White
Write-Host "   Ollama    : http://localhost:11434" -ForegroundColor White
Write-Host ""

Start-Process "http://localhost:3000"
