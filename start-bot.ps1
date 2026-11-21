# VOLSHi bots — start one bot.
# Run this in PowerShell, in D:\Discord\bots. It starts the persona
# picked by CARTRIDGE (from .env, or from -EnvFile, or from -Cartridge).
# Your .env files are never touched. Your data/ folder (the K-record,
# the bot's memory) is never touched either.
# Usage:
#   .\start-bot.ps1
#   .\start-bot.ps1 -Cartridge cartridges/elara.json
#   .\start-bot.ps1 -EnvFile .env.elara
#   .\start-bot.ps1 -DryRun
param(
    [string]$Cartridge = "",
    [string]$EnvFile = "",
    [switch]$DryRun
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Set-Location $PSScriptRoot

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "python is not on PATH. Install Python 3.11 or newer, then run this again."
}

$envFile = if ($EnvFile) { $EnvFile } else { ".env" }
if (-not (Test-Path $envFile)) {
    throw "No $envFile here. Copy .env.example to $envFile and fill in DISCORD_TOKEN and META_MODEL_API_KEY first."
}
# Load the env file into this window (same rules as the bot's loader:
# KEY=VALUE, # comments, quotes stripped, a real env var wins).
foreach ($raw in [System.IO.File]::ReadAllLines((Resolve-Path $envFile))) {
    $line = $raw.Trim()
    if (-not $line -or $line.StartsWith("#") -or -not $line.Contains("=")) { continue }
    $key, $value = $line.Split("=", 2)
    $key = $key.Trim()
    $value = $value.Trim().Trim('"').Trim("'")
    if ($key -and -not (Test-Path "Env:$key")) {
        Set-Item "Env:$key" $value
    }
}

if ($Cartridge) {
    $env:CARTRIDGE = $Cartridge
}
$cartridge = if ($env:CARTRIDGE) { $env:CARTRIDGE } else { "cartridges/archetron.json" }
if (-not (Test-Path $cartridge)) {
    throw "Cartridge not found: $cartridge"
}
Write-Host "Starting with cartridge: $cartridge"

if ($DryRun) {
    python -m bot --dry-run
} else {
    python -m bot
}
