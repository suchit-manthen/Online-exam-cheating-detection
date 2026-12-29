<#
.SYNOPSIS
    Packages backend/ with a Hugging Face Spaces Docker README + PORT=7860
    and pushes directly to your Hugging Face Space repository.

.EXAMPLE
    .\scripts\deploy_hf_space.ps1 -SpaceUrl "https://huggingface.co/spaces/suchit-manthen/secureexam-api"
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$SpaceUrl,

    [string]$CommitMessage = "Deploy SecureExam AI backend to Hugging Face Spaces"
)

$ErrorActionPreference = "Stop"

$gitExe = if (Get-Command git -ErrorAction SilentlyContinue) { "git" } else { "C:\Program Files\Git\cmd\git.exe" }
if (-not (Test-Path $gitExe) -and $gitExe -ne "git") {
    throw "git executable not found."
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$backendDir = Join-Path $repoRoot "backend"
$stageDir = Join-Path $env:TEMP ("secureexam-hf-space-" + [guid]::NewGuid().ToString("N").Substring(0, 8))

Write-Host "Cloning Space repository: $SpaceUrl" -ForegroundColor Cyan
& $gitExe clone $SpaceUrl $stageDir
if ($LASTEXITCODE -ne 0) {
    throw "Failed to clone $SpaceUrl. Make sure the Space exists and you have a Hugging Face Write Access Token ready."
}

try {
    # Clean existing tracked files except .git
    Get-ChildItem -Path $stageDir -Force | Where-Object { $_.Name -ne ".git" } | Remove-Item -Recurse -Force

    # Copy backend source excluding local venv, env secrets, caches, tests, and model weights
    $excludeDirs = @(".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache", "tests")
    $excludeFiles = @(".env", "*.pyc", "*.pyo", "*.pt", "*.onnx", "*.log")

    $robocopyArgs = @($backendDir, $stageDir, "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/NP")
    $robocopyArgs += "/XD"
    $robocopyArgs += $excludeDirs
    $robocopyArgs += "/XF"
    $robocopyArgs += $excludeFiles

    & robocopy @robocopyArgs | Out-Null
    if ($LASTEXITCODE -ge 8) {
        throw "robocopy failed with exit code $LASTEXITCODE"
    }

    # Ensure Dockerfile defaults to PORT=7860 for Hugging Face Spaces
    $dockerfilePath = Join-Path $stageDir "Dockerfile"
    $dockerContent = Get-Content -Path $dockerfilePath -Raw -Encoding UTF8
    $dockerContent = $dockerContent -replace "PORT=5000", "PORT=7860"
    $dockerContent = $dockerContent -replace "EXPOSE 5000", "EXPOSE 7860"
    $dockerContent = $dockerContent -replace "PORT:-5000", "PORT:-7860"
    [System.IO.File]::WriteAllText($dockerfilePath, ($dockerContent -replace "`r`n", "`n"), [System.Text.UTF8Encoding]::new($false))

    # Write Hugging Face Space YAML frontmatter README.md
    $readmeContent = @'
---
title: SecureExam AI Proctoring API
emoji: 🛡️
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# SecureExam AI Proctoring API

Production Flask + MediaPipe + YOLO11 + DeepFace backend for SecureExam.

- Health: `/health`
- Database Readiness: `/ready`
- Embeddable SDK: `/sdk/secureexam-proctor.js`
'@
    $readmePath = Join-Path $stageDir "README.md"
    [System.IO.File]::WriteAllText($readmePath, ($readmeContent -replace "`r`n", "`n"), [System.Text.UTF8Encoding]::new($false))

    Push-Location $stageDir
    try {
        & $gitExe add .
        $status = & $gitExe status --porcelain
        if (-not $status) {
            Write-Host "Space is already up to date with backend/." -ForegroundColor Yellow
            return
        }
        & $gitExe commit -m $CommitMessage
        if ($LASTEXITCODE -ne 0) { throw "git commit failed" }

        Write-Host "Pushing backend to Hugging Face Space..." -ForegroundColor Cyan
        & $gitExe push origin main
        if ($LASTEXITCODE -ne 0) { throw "git push failed" }

        Write-Host "Done! Watch the build logs in your Hugging Face Space Logs tab." -ForegroundColor Green
    } finally {
        Pop-Location
    }
} finally {
    if (Test-Path $stageDir) {
        Remove-Item -Path $stageDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
