# VOLSHi bots — start the bot.
# Run this in PowerShell, in D:\Discord\bots. It starts the persona
# picked by CARTRIDGE in .env (archetron, elara, or caveman).
# Your .env is never touched. Your data/ folder (the K-record, the
# bot's memory) is never touched either.
# Usage:
#   .\start-bot.ps1
#   .\start-bot.ps1 -Cartridge cartridges/elara.json
#   .\start-bot.ps1 -DryRun
param(
    [string]$Cartridge = "",
    [switch]$DryRun
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Set-Location $PSScriptRoot

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "python is not on PATH. Install Python 3.11 or newer, then run this again."
}
if (-not (Test-Path .env)) {
    throw "No .env here. Copy .env.example to .env and fill in DISCORD_TOKEN and META_MODEL_API_KEY first."
}
if ($Cartridge) {
    if (-not (Test-Path $Cartridge)) {
        throw "Cartridge not found: $Cartridge"
    }
    $env:CARTRIDGE = $Cartridge
    Write-Host "Starting with cartridge: $Cartridge"
}
if ($DryRun) {
    python -m bot --dry-run
} else {
    python -m bot
}
