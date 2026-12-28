# 构建 Windows 可执行程序（需已安装 PyInstaller，见 docs/dev/DEVELOPMENT.md）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    Write-Host "未找到项目虚拟环境: $python"
    exit 1
}

& $python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "未安装 PyInstaller。请在获得授权后执行："
    Write-Host "  .venv\Scripts\python.exe -m pip install pyinstaller"
    Write-Host "然后重新运行本脚本。"
    exit 1
}

Push-Location $root
try {
    & $python -m PyInstaller --noconfirm --clean "build\pyinstaller.spec"
    if ($LASTEXITCODE -ne 0) {
        Write-Host "构建失败，退出码 $LASTEXITCODE"
        exit $LASTEXITCODE
    }
    # 许可、版本与用户文档放到发布根目录，便于用户在不进入 _internal 的情况下查看。
    $distDir = Join-Path $root "dist\DouyinLiveRecorder"
    foreach ($name in @("LICENSE", "THIRD_PARTY_NOTICES.txt", "SOURCE-MANIFEST.csv", "FFMPEG-SOURCE-OFFER.txt", "README.md", "CHANGELOG.md", "VERSION.txt")) {
        $src = Join-Path $root $name
        if (Test-Path $src) { Copy-Item -LiteralPath $src -Destination $distDir -Force }
    }
    $licSrc = Join-Path $root "LICENSES"
    if (Test-Path $licSrc) {
        Copy-Item -LiteralPath $licSrc -Destination (Join-Path $distDir "LICENSES") -Recurse -Force
    }
    $version = (Get-Content -LiteralPath (Join-Path $root "VERSION.txt") -Raw).Trim()
    foreach ($rel in @("docs\user", "docs\screenshots\release-$version")) {
        $src = Join-Path $root $rel
        if (-not (Test-Path $src)) { continue }
        $dst = Join-Path $distDir $rel
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
        Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force
    }
    $knownIssues = Join-Path $root "docs\releases\v$version\KNOWN-ISSUES.md"
    if (Test-Path $knownIssues) {
        $kiDst = Join-Path $distDir "docs\releases\v$version"
        New-Item -ItemType Directory -Force -Path $kiDst | Out-Null
        Copy-Item -LiteralPath $knownIssues -Destination $kiDst -Force
    }
    Write-Host "构建完成: dist\DouyinLiveRecorder\DouyinLiveRecorder.exe"
} finally {
    Pop-Location
}
