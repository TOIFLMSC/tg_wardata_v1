param([ValidateSet("start","stop","status")][string]$Action="start")
$ErrorActionPreference="Stop"
$root=Split-Path -Parent $PSScriptRoot
$python=Join-Path $root ".venv\Scripts\python.exe"
Push-Location -LiteralPath $root
try {
    if ($Action -eq "stop") {
        & $python -m wardata shutdown
        exit $LASTEXITCODE
    }
    if ($Action -eq "status") {
        & $python -m wardata doctor
        exit $LASTEXITCODE
    }
    if (-not (Test-Path -LiteralPath "web\dist\index.html")) { throw "Run pnpm --dir web run build first" }
    $process=Start-Process -FilePath $python -ArgumentList "-m","wardata","serve" -WorkingDirectory $root -WindowStyle Hidden -PassThru
    for ($i=0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 2
        $result=& $python -m wardata doctor
        if ($LASTEXITCODE -eq 0) {
            Write-Output $result
            Write-Output "http://127.0.0.1:8741"
            exit 0
        }
        if ($process.HasExited) {break}
    }
    Write-Output $result
    throw "WarData is not ready. Check status and run python -m wardata serve in the foreground for diagnostics."
} finally {
    Pop-Location
}
