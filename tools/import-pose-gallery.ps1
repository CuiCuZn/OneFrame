param(
    [string]$Path = (Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) "ai-pose-gallery-zh"),
    [string]$Repo = "https://github.com/anhao/ai-pose-gallery-zh.git",
    [string]$BaseUrl = "http://127.0.0.1:8787",
    [string]$Token = ""
)

$ErrorActionPreference = "Stop"

$headers = @{}
if ($Token.Trim()) {
    $headers["Authorization"] = "Bearer $($Token.Trim())"
}

Write-Host ""
Write-Host "  OneFrame - import pose gallery" -ForegroundColor Cyan
Write-Host "  target: $Path"
Write-Host ""

try {
    Invoke-RestMethod "$BaseUrl/api/health" -TimeoutSec 3 | Out-Null
} catch {
    Write-Host "[x] OneFrame is not running at $BaseUrl. Start it first (start.bat)." -ForegroundColor Red
    exit 1
}

if (Test-Path (Join-Path $Path "data\pose-zh.json")) {
    Write-Host "[1/2] Using existing checkout."
} else {
    Write-Host "[1/2] Cloning ai-pose-gallery-zh (about 1.1 GB, first run only)..."
    if (Test-Path $Path) {
        Write-Host "[x] $Path exists but is not a pose gallery checkout. Remove it or pass -Path." -ForegroundColor Red
        exit 1
    }
    git clone --depth 1 $Repo $Path
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[x] git clone failed. Check network/proxy and retry." -ForegroundColor Red
        exit 1
    }
}

$normTarget = [IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
$settings = Invoke-RestMethod "$BaseUrl/api/settings" -Headers $headers
$roots = [string]$settings.library_roots
$existingRoots = @($roots -split ';' | ForEach-Object { $_.Trim() } | Where-Object { $_ } | ForEach-Object { [IO.Path]::GetFullPath($_).TrimEnd('\', '/') })
if ($existingRoots -notcontains $normTarget) {
    $newRoots = if ($roots.Trim()) { "$roots;$normTarget" } else { $normTarget }
    $bodyBytes = [Text.Encoding]::UTF8.GetBytes((@{ values = @{ library_roots = $newRoots } } | ConvertTo-Json -Depth 4))
    Invoke-RestMethod "$BaseUrl/api/settings" -Method Put -Headers $headers -Body $bodyBytes -ContentType "application/json; charset=utf-8" | Out-Null
    Write-Host "      Added library root: $normTarget"
}

Write-Host "[2/2] Indexing metadata and thumbnails..."
$importBytes = [Text.Encoding]::UTF8.GetBytes((@{ mode = "pose_gallery"; path = $normTarget; kind = "other" } | ConvertTo-Json))
$result = Invoke-RestMethod "$BaseUrl/api/library/import" -Method Post -Headers $headers -Body $importBytes -ContentType "application/json; charset=utf-8"
Write-Host ""
Write-Host "Done. scanned=$($result.scanned) added=$($result.added)" -ForegroundColor Green
Write-Host "Open $BaseUrl/#/library to browse."
