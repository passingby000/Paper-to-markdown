<#
.SYNOPSIS
构建免安装的 GLM-OCR 拖拽版 EXE 和 ZIP。

.DESCRIPTION
在项目根目录运行本脚本。脚本会安装 PyInstaller，执行测试，构建单文件控制台程序，
并把 EXE、config.ini、说明书.md 打包到 dist\GLM-OCR便携版.zip。

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\build_portable.ps1
#>

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$ReleaseRoot = Join-Path $ProjectRoot "dist\GLM-OCR便携版"
$ZipPath = Join-Path $ProjectRoot "dist\GLM-OCR便携版.zip"

if (-not (Test-Path -LiteralPath $Python)) {
    throw "未找到项目虚拟环境：$Python"
}

& $Python -m pip install "pyinstaller>=6.14,<7"
& $Python -m pytest

Remove-Item -LiteralPath (Join-Path $ProjectRoot "build\pyinstaller") -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $ReleaseRoot -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $ZipPath -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Path $ReleaseRoot -Force | Out-Null

& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --console `
    --name "GLM-OCR助手" `
    --paths (Join-Path $ProjectRoot "src") `
    --collect-data glmocr `
    --exclude-module mcp `
    --exclude-module pytest `
    --workpath (Join-Path $ProjectRoot "build\pyinstaller") `
    --specpath (Join-Path $ProjectRoot "build") `
    --distpath $ReleaseRoot `
    (Join-Path $ProjectRoot "src\glm_ocr_desktop\app.py")

Copy-Item -LiteralPath (Join-Path $ProjectRoot "config.ini") -Destination $ReleaseRoot
Copy-Item -LiteralPath (Join-Path $ProjectRoot "说明书.md") -Destination $ReleaseRoot
Compress-Archive -Path (Join-Path $ReleaseRoot "*") -DestinationPath $ZipPath -CompressionLevel Optimal

$Hash = Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256
$SizeMb = [math]::Round((Get-Item -LiteralPath $ZipPath).Length / 1MB, 2)
Write-Host "构建完成：$ZipPath"
Write-Host "大小：$SizeMb MB"
Write-Host "SHA-256：$($Hash.Hash)"
