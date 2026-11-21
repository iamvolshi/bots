# VOLSHi bots — start all three bots, each in its own window.
# ARCHETRON from .env, Elara from .env.elara, Caveman from .env.caveman.
# Each window runs start-bot.ps1, which loads that bot's env file and
# starts python -m bot. Records stay separate: data/<persona>/ each.
# Stop any bot already running in another window with Ctrl+C first,
# or two copies of the same bot will fight over one token.
# A bot is skipped, with the reason printed, when its env file is
# missing or has no DISCORD_TOKEN. Make a missing one like this:
#   Copy-Item .env .env.elara
#   then open it in Notepad, swap DISCORD_TOKEN for that bot's token
#   (Developer Portal > the app > Bot > Reset Token, copy it straight
#   into the file) and set its CARTRIDGE line. Same for .env.caveman.
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\start-all-bots.ps1
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Set-Location $PSScriptRoot

# Guard: refuse to start a second copy while one is already running.
try {
    $running = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction Stop |
        Where-Object { $_.CommandLine -match '-m bot' }
    if ($running) {
        Write-Host "A bot is already running in another window. Stop it with Ctrl+C there first, then run this again."
        $running | ForEach-Object { Write-Host "  $($_.ProcessId): $($_.CommandLine)" }
        exit 1
    }
} catch {
    Write-Host "Could not check for a running bot, continuing anyway."
}

$bots = @(
    @{ Name = "ARCHETRON"; EnvFile = ".env";         Cartridge = "cartridges/archetron.json" },
    @{ Name = "Elara";     EnvFile = ".env.elara";   Cartridge = "cartridges/elara.json" },
    @{ Name = "Caveman";   EnvFile = ".env.caveman"; Cartridge = "cartridges/caveman.json" }
)

$script = Join-Path $PSScriptRoot "start-bot.ps1"
$started = 0
foreach ($bot in $bots) {
    if (-not (Test-Path $bot.EnvFile)) {
        Write-Host "Skipping $($bot.Name): $($bot.EnvFile) not found. Make it with: Copy-Item .env $($bot.EnvFile)"
        continue
    }
    $token = $null
    foreach ($raw in [System.IO.File]::ReadAllLines((Resolve-Path $bot.EnvFile))) {
        $line = $raw.Trim()
        if ($line.StartsWith("DISCORD_TOKEN=")) {
            $token = $line.Substring("DISCORD_TOKEN=".Length).Trim().Trim('"').Trim("'")
        }
    }
    if (-not $token) {
        Write-Host "Skipping $($bot.Name): no DISCORD_TOKEN in $($bot.EnvFile)."
        continue
    }
    if (-not (Test-Path $bot.Cartridge)) {
        Write-Host "Skipping $($bot.Name): cartridge not found: $($bot.Cartridge)"
        continue
    }
    Start-Process powershell -WorkingDirectory $PSScriptRoot -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "`$host.UI.RawUI.WindowTitle = '$($bot.Name)'; & '$script' -EnvFile $($bot.EnvFile)"
    Write-Host "Started $($bot.Name) in its own window."
    $started++
}
Write-Host "Started $started of 3 bots."
