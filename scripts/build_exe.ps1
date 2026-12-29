param(
    [string]$Python = "python"
)

# 一键打包 Windows 单文件 exe（本地和 GitHub Actions 共用）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root "backend"
$exe = Join-Path $backend "dist\Pomelo文创.exe"
$releaseExe = Join-Path $backend "dist\Pomelo-Wenchuang-Windows.exe"

Push-Location -LiteralPath $backend
try {
    $env:PYTHONUTF8 = "1"
    & $Python -X utf8 -m PyInstaller `
        --noconfirm --clean --onefile --console `
        --name "Pomelo文创" `
        --icon "app.ico" `
        --add-data "web;web" `
        --add-data "database\schema.sql;database" `
        --hidden-import uvicorn.logging `
        --hidden-import uvicorn.protocols `
        --hidden-import uvicorn.protocols.http `
        --hidden-import uvicorn.protocols.http.auto `
        --hidden-import uvicorn.protocols.websockets `
        --hidden-import uvicorn.protocols.websockets.auto `
        --hidden-import uvicorn.lifespan `
        --hidden-import uvicorn.lifespan.on `
        --hidden-import python_multipart `
        --hidden-import multipart `
        --hidden-import requests `
        --collect-submodules engine `
        --collect-submodules routes `
        --collect-submodules database `
        main.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller 打包失败，退出码：$LASTEXITCODE"
    }
} finally {
    Pop-Location
}

if (-not (Test-Path -LiteralPath $exe)) {
    throw "打包完成但未找到产物：$exe"
}

# GitHub Release 资产名只接受 ASCII，另存一份英文名用于发布
Copy-Item -LiteralPath $exe -Destination $releaseExe -Force
$info = Get-Item -LiteralPath $releaseExe
Write-Host "打包成功：$($info.FullName)（$([math]::Round($info.Length / 1MB, 2)) MB）"