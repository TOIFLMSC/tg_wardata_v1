# Run in a local PowerShell window after wardata init. No plaintext on disk.
$ErrorActionPreference = 'Stop'
$root = if ($env:WARDATA_HOME) { $env:WARDATA_HOME } else { Join-Path $PSScriptRoot '../data' }
if (-not (Test-Path -LiteralPath (Join-Path $root 'admin') -PathType Leaf)) {
    throw 'Run wardata init first'
}
$Host.UI.RawUI.WindowTitle = 'WarData - OpenAI API key'
Write-Host 'Paste the API key only (sk-...). Press Enter. Do not paste a command.'
do {
    $key = Read-Host 'OpenAI API key for WarData (hidden)' -AsSecureString
    try {
        $valid = [Net.NetworkCredential]::new('', $key).Password.Trim() -cmatch '^sk-[A-Za-z0-9._-]{20,}$'
        if ($valid) {
            $key | ConvertFrom-SecureString | Set-Content -LiteralPath (Join-Path $root 'openai.dpapi') -Encoding ascii
        } else {
            Write-Host 'Unexpected format. Copy the full key and try again.' -ForegroundColor Yellow
        }
    } finally {
        $key.Dispose()
    }
} until ($valid)
Write-Host 'Saved for the current Windows user. This window will close.' -ForegroundColor Green
Start-Sleep -Seconds 4
