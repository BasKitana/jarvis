# Store your Cartesia API key where Jarvis loads it (Windows User environment).
# Run once in PowerShell:  .\jarvis_set_cartesia_key.ps1
# Then restart Jarvis.

$key = Read-Host "Paste your Cartesia API key (sk_car_...)"
if (-not $key -or $key.Length -lt 10) {
    Write-Error "No key entered."
    exit 1
}
[Environment]::SetEnvironmentVariable("CARTESIA_API_KEY", $key.Trim(), "User")
$env:CARTESIA_API_KEY = $key.Trim()
Write-Host "CARTESIA_API_KEY saved. Restart Jarvis (say 'restart yourself')."
