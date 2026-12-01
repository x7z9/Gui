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
$PSNativeCommandUseErrorActionPreference = $false  # PowerShell 7+
# pip and PyInstaller write warnings to stderr; merging it must not abort the build
$repo = (Resolve-Path "$PSScriptRoot/../../..").Path
$out = Join-Path $repo $OutDir
New-Item -ItemType Directory -Force -Path $out | Out-Null
$version = (Select-String -Path "$repo/gui/backend/version.py" -Pattern 'VERSION = "([^"]+)"').Matches[0].Groups[1].Value
Write-Host "FoamFlow Studio $version · windows build"

# Use the interpreter this script runs under, not `py`: on the CI runner the
# dependencies (and PyInstaller) are installed with `python`, while `py` can pick a
# different install — then the frozen app is missing numpy/fastapi at build time.
$python = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $python) { $python = (Get-Command py -ErrorAction Stop) }
if (-not $SkipPyInstaller) {
  & $python.Source -m pip install --quiet --disable-pip-version-check pyinstaller 2>&1 |
    ForEach-Object { Write-Host $_ }
  if ($LASTEXITCODE -ne 0) { throw "pip install pyinstaller failed ($LASTEXITCODE)" }
  & $python.Source -m PyInstaller "$PSScriptRoot/foamflow-win.spec" --noconfirm `
      --distpath "$repo/dist" --workpath "$repo/build/pyinstaller" 2>&1 |
    ForEach-Object { Write-Host $_ }
  if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)" }
}
$app = Join-Path $repo "dist/FoamFlow Studio"
if (-not (Test-Path (Join-Path $app "FoamFlow Studio.exe"))) {
  throw "PyInstaller did not produce dist/FoamFlow Studio/FoamFlow Studio.exe"
}

# ---------------- code signing (optional) ----------------
# Without a certificate Windows SmartScreen says "unrecognized app" — which is what an
# unsigned publisher looks like, not a virus report. Provide a base64 PFX in
# FOAMFLOW_WIN_CERT_BASE64 (+ FOAMFLOW_WIN_CERT_PASSWORD) and everything is signed.
$certB64 = $env:FOAMFLOW_WIN_CERT_BASE64
$sign = $null
if ($certB64) {
  $pfx = Join-Path $env:RUNNER_TEMP "foamflow-cert.pfx"
  [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($certB64))
  $sign = $pfx
  Write-Host "signing: certificate provided"
} else {
  Write-Host "signing: no certificate (FOAMFLOW_WIN_CERT_BASE64) — the build is unsigned and Windows will warn"
}
function Sign-File([string]$path) {
  if (-not $sign -or -not (Test-Path $path)) { return }
  & signtool.exe sign /fd SHA256 /f $sign /p $env:FOAMFLOW_WIN_CERT_PASSWORD `
      /tr http://timestamp.digicert.com /td SHA256 $path
  if ($LASTEXITCODE -ne 0) {
    throw "signtool failed on $(Split-Path -Leaf $path) ($LASTEXITCODE) — refusing to ship it unsigned"
  } else {
    Write-Host "signed $(Split-Path -Leaf $path)"
  }
}

# the launcher script a user can double-click, next to the exe
Copy-Item "$PSScriptRoot/foamflow.bat" (Join-Path $app "FoamFlow Studio.bat")

Sign-File (Join-Path $app "FoamFlow Studio.exe")

$zip = [System.IO.Path]::GetFullPath((Join-Path $out "foamflow-studio-$version-win64.zip"))
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path "$app/*" -DestinationPath $zip
Write-Host "zip  -> $zip (a zip cannot carry a signature; the exe inside is signed)"

$wix = $env:WIXBIN
if (-not $wix) {
  $candle = Get-Command candle.exe -ErrorAction SilentlyContinue
  if ($candle) { $wix = Split-Path $candle.Source }
}
if (-not $wix -and (Test-Path "$env:WIX\bin\candle.exe")) { $wix = "$env:WIX\bin" }
if (-not $wix -and (Test-Path "build/wix-bin")) { $wix = (Resolve-Path "build/wix-bin").Path }
Write-Host "wix: $(if ($wix) { $wix } else { 'not found' })"
if ($wix -and (Test-Path (Join-Path $wix "candle.exe"))) {
  $msi = Join-Path $out "FoamFlow-Studio-$version-x64.msi"
  # absolute, because light.exe runs from $PSScriptRoot below
  $msiFull = [System.IO.Path]::GetFullPath($msi)
  $work = Join-Path $repo "build/wix"
  $harvest = Join-Path $work "harvest.wxs"
  $appObj = Join-Path $work "app.wixobj"
  $harvestObj = Join-Path $work "harvest.wixobj"
  New-Item -ItemType Directory -Force -Path $work | Out-Null
  # heat harvests the whole folder build: every DLL and data file becomes a
  # component, so the MSI installs exactly what the zip contains.
  & (Join-Path $wix "heat.exe") dir $app -cg AppFiles -dr APPLICATIONFOLDER -gg -srd `
      -var var.AppDir -out $harvest -sfrag -sreg
  if ($LASTEXITCODE -ne 0 -or -not (Test-Path $harvest)) { throw "heat.exe failed (no $harvest)" }
  Push-Location $PSScriptRoot
  try {
    & (Join-Path $wix "candle.exe") -nologo -dVersion="$version" -dAppDir="$app" `
        -out $appObj "$PSScriptRoot/foamflow.wxs"
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $appObj)) { throw "candle.exe failed on foamflow.wxs" }
    & (Join-Path $wix "candle.exe") -nologo -dVersion="$version" -dAppDir="$app" `
        -out $harvestObj $harvest
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $harvestObj)) { throw "candle.exe failed on harvest.wxs" }
    $lightLog = Join-Path $work "light.log"
    # per-user install: ICE38 (HKCU key path), ICE64 (user-profile RemoveFile) and
    # ICE91 (per-profile copy) all assume a per-machine layout, so they are off.
    & (Join-Path $wix "light.exe") -nologo -ext WixUIExtension `
        -sice:ICE38 -sice:ICE64 -sice:ICE61 -sice:ICE91 `
        -out $msiFull $appObj $harvestObj 2>&1 | Tee-Object -FilePath $lightLog
    $lightCode = $LASTEXITCODE
    if ($lightCode -ne 0) {
      # repeat the errors alone: the full output is mostly ICE91 warnings
      Get-Content $lightLog | Select-String -Pattern ": error " | ForEach-Object { Write-Host $_ }
      throw "light.exe failed ($lightCode), see build/wix/light.log"
    }
    if (-not (Test-Path $msiFull)) { throw "light.exe reported success but $msiFull is missing" }
    Sign-File $msiFull
    if ($sign) {
      # prove it: get-AuthenticodeSignature must see a valid signer on both files
      foreach ($f in @((Join-Path $app "FoamFlow Studio.exe"), $msiFull)) {
        $sig = Get-AuthenticodeSignature $f
        Write-Host ("signature {0}: {1} ({2})" -f (Split-Path -Leaf $f), $sig.Status, $sig.SignerCertificate.Subject)
        if ($sig.Status -ne 'Valid') {
          throw "signature check failed for ${f}: $($sig.Status)"
        }
      }
    }
    Write-Host "msi  -> $msiFull"
  } finally { Pop-Location }
} else {
  Write-Warning "WiX not found: skipping the MSI (install the WiX toolset, or set WIXBIN). The zip and the folder build are complete."
}
# checksums, same convention as the Linux release
$files = @(Get-ChildItem -Path (Join-Path $out "*") -Include *.zip,*.msi -File)
if (-not $files) { throw "nothing was built in $out" }
if ($files) {
  $lines = $files | ForEach-Object { "{0}  {1}" -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.Name }
  Set-Content -Path (Join-Path $out "SHA256SUMS") -Value $lines -Encoding ascii
  Write-Host "SHA256SUMS written"
}
