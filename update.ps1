# VOLSHi bots — one-command update.
# Run this in PowerShell, in D:\Discord\bots, AFTER stopping the
# bot with Ctrl+C. It pulls the latest code from GitHub, installs
# any new dependencies, and starts the bot again.
# Your .env is never touched by git pull (it is gitignored).
# Your data/ folder (the K-record, the bot's memory) is never
# touched either — it is gitignored and lives only on this box.
# Your cartridge files are tracked, but a pull never overwrites a
# cartridge you edited locally unless you committed it.
# Usage:
#   .\update.ps1
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

git pull origin main
pip install --isolated --index-url https://pypi.org/simple -r requirements.txt
python -m bot
