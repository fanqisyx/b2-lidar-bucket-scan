$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $PSScriptRoot
try {
$env:TMP=$env:TEMP=Join-Path $root '构建'
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYINSTALLER_CONFIG_DIR=Join-Path $env:TMP 'pyi'
$web=Join-Path $PSScriptRoot 'web'
$build=Join-Path $root '构建'
$dest=Join-Path $root '交付'
$stage=Join-Path $build '成品'
[void][IO.Directory]::CreateDirectory($build)
[void][IO.Directory]::CreateDirectory($dest)
python -B -m PyInstaller --noconfirm --onedir --windowed --noupx --name B2桶位定位 --icon "$web\b2.ico" --add-data "$web;web" --distpath "$stage" --workpath "$build\work" --specpath "$build" "$PSScriptRoot\main.py"
if($LASTEXITCODE -ne 0){throw 'PyInstaller failed'}
$source=Join-Path $stage 'B2桶位定位'
$target=Join-Path $dest 'B2桶位定位-1.0.3'
[void][IO.Directory]::CreateDirectory($target)
Get-ChildItem -LiteralPath $source | Copy-Item -Destination $target -Recurse -Force
Get-ChildItem -LiteralPath "$PSScriptRoot\运行包附页" -ErrorAction SilentlyContinue | Copy-Item -Destination $target -Recurse -Force
Write-Output "Build done $target"
} finally { Pop-Location }
