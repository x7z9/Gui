# Build the Windows application: a folder build + a portable zip + an MSI.
#
#   pwsh -File gui/packaging/windows/build-windows.ps1
#
# Needs: Python 3.10+, PyInstaller, and (for the MSI) the WiX toolset
# (candle.exe + light.exe on PATH, or WIXBIN pointing at their folder).
# Each step is optional: without WiX you still get the folder and the zip, and the
# script says so instead of failing.
[CmdletBinding()]
param(
  [string]$OutDir = "dist/windows",
  [switch]$SkipPyInstaller
)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path "$PSScriptRoot/../../..").Path
$out = Join-Path $repo $OutDir
New-Item -ItemType Directory -Force -Path $out | Out-Null
$version = (Select-String -Path "$repo/gui/backend/version.py" -Pattern 'VERSION = "([^"]+)"').Matches[0].Groups[1].Value
Write-Host "FoamFlow Studio $version · windows build"

if (-not $SkipPyInstaller) {
  py -m pip install --quiet --disable-pip-version-check pyinstaller
  py -m PyInstaller "$PSScriptRoot/foamflow-win.spec" --noconfirm --distpath "$repo/dist" --workpath "$repo/build/pyinstaller"
}
$app = Join-Path $repo "dist/FoamFlow Studio"
if (-not (Test-Path $app)) { throw "PyInstaller did not produce dist/FoamFlow Studio" }

# the launcher script a user can double-click, next to the exe
Copy-Item "$PSScriptRoot/foamflow.bat" (Join-Path $app "FoamFlow Studio.bat")

$zip = Join-Path $out "foamflow-studio-$version-win64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path "$app/*" -DestinationPath $zip
Write-Host "zip  -> $zip"

$wix = $env:WIXBIN
if (-not $wix) {
  $candle = Get-Command candle.exe -ErrorAction SilentlyContinue
  if ($candle) { $wix = Split-Path $candle.Source }
}
if ($wix -and (Test-Path (Join-Path $wix "candle.exe"))) {
  $msi = Join-Path $out "FoamFlow-Studio-$version-x64.msi"
  $work = Join-Path $repo "build/wix"
  New-Item -ItemType Directory -Force -Path $work | Out-Null
  # heat harvests the whole folder build: every DLL and data file becomes a
  # component, so the MSI installs exactly what the zip contains.
  & (Join-Path $wix "heat.exe") dir $app -cg AppFiles -dr APPLICATIONFOLDER -gg -srd `
      -var var.AppDir -out (Join-Path $work "harvest.wxs") -sfrag -sreg
  if ($LASTEXITCODE -ne 0) { throw "heat.exe failed" }
  Push-Location $PSScriptRoot
  try {
    & (Join-Path $wix "candle.exe") -nologo -dVersion="$version" -dAppDir="$app" `
        -out (Join-Path $work "app.wixobj") "$PSScriptRoot/foamflow.wxs"
    & (Join-Path $wix "candle.exe") -nologo -dVersion="$version" -dAppDir="$app" `
        -out (Join-Path $work "harvest.wixobj") (Join-Path $work "harvest.wxs")
    & (Join-Path $wix "light.exe") -nologo -ext WixUIExtension -sice:ICE61 `
        -out $msi (Join-Path $work "app.wixobj") (Join-Path $work "harvest.wixobj")
    if ($LASTEXITCODE -ne 0) { throw "light.exe failed" }
    Write-Host "msi  -> $msi"
  } finally { Pop-Location }
} else {
  Write-Warning "WiX not found: skipping the MSI (install the WiX toolset, or set WIXBIN). The zip and the folder build are complete."
}
# checksums, same convention as the Linux release
$files = Get-ChildItem $out -Include *.zip,*.msi -File
if ($files) {
  $lines = $files | ForEach-Object { "{0}  {1}" -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.Name }
  Set-Content -Path (Join-Path $out "SHA256SUMS") -Value $lines -Encoding ascii
  Write-Host "SHA256SUMS written"
}
