# Build Tandem for Windows: Tandem-<version>-windows-x64-setup.exe (Inno Setup, per-user) and
# Tandem-<version>-windows-x64-portable.zip (Tandem.exe inside), then smoke-test the frozen app.
#   powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
# Needs: Python 3.12 (python.org or `py -3.12`), and Inno Setup 6 for the installer (winget install JRSoftware.InnoSetup
# or choco install innosetup). Without Inno Setup it still builds the portable zip and says so.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
$Root = (Get-Location).Path
$Version = (Select-String -Path pyproject.toml -Pattern '^version = "(.+)"').Matches[0].Groups[1].Value
$Build = Join-Path $Root "build"
New-Item -ItemType Directory -Force -Path $Build | Out-Null

Write-Host "== Python environment"
$Venv = Join-Path $Build "venv-win"
if (-not (Test-Path "$Venv\Scripts\python.exe")) {
  if (Get-Command uv -ErrorAction SilentlyContinue) { uv venv -q -p 3.12 $Venv }
  elseif (Get-Command py -ErrorAction SilentlyContinue) { py -3.12 -m venv $Venv }
  else { python -m venv $Venv }
}
$Py = "$Venv\Scripts\python.exe"
if (Get-Command uv -ErrorAction SilentlyContinue) {
  uv pip install -q --python $Py ".[desktop]" "pyinstaller>=6.10"   # uv-made venvs have no pip
} else {
  & $Py -m pip install -q --upgrade pip
  & $Py -m pip install -q ".[desktop]" "pyinstaller>=6.10"
}
if ($LASTEXITCODE) { throw "installing Tandem and PyInstaller failed" }

Write-Host "== Freeze with PyInstaller (one folder: Tandem.exe windowed, tandem-cli.exe console)"
Remove-Item -Recurse -Force "$Build\dist", "$Build\work" -ErrorAction SilentlyContinue
& $Py -m PyInstaller --noconfirm --log-level WARN --distpath "$Build\dist" --workpath "$Build\work" packaging\tandem.spec
if ($LASTEXITCODE) { throw "PyInstaller failed" }
$App = "$Build\dist\Tandem"
# Windows file names ignore case, so the console command can't be tandem.exe next to Tandem.exe.
# A .com file is found first by `tandem` in a terminal (PATHEXT lists .COM before .EXE), the way devenv.com works.
Move-Item -Force "$App\tandem-cli.exe" "$App\tandem.com"
Copy-Item packaging\windows\tandem.ico "$App\tandem.ico"

Write-Host "== Smoke test"
$env:TANDEM_HOME = Join-Path $env:TEMP ("tandem-smoke-" + [guid]::NewGuid())
function Tok { @{ "X-Tandem-Token" = "$(Get-Content (Join-Path $env:TANDEM_HOME token) -ErrorAction SilentlyContinue)".Trim() } }
$Port = 7898
& "$App\tandem.com" selftest
if ($LASTEXITCODE) { throw "selftest failed (bundled files or sqlite-vec)" }
& "$App\tandem.com" --version
$p = Start-Process -FilePath "$App\tandem.com" -ArgumentList "up", "--port", $Port -PassThru -WindowStyle Hidden `
  -RedirectStandardOutput "$Build\smoke-up.log" -RedirectStandardError "$Build\smoke-up.err"
$ok = $false
for ($i = 0; $i -lt 120; $i++) {
  Start-Sleep -Milliseconds 500
  try { $s = Invoke-RestMethod "http://127.0.0.1:$Port/api/status" -Headers (Tok); if ($s.daemon) { $ok = $true; break } } catch {}
  if ($p.HasExited) { break }
}
if (-not $ok) { Get-Content "$Build\smoke-up.log", "$Build\smoke-up.err" -ErrorAction SilentlyContinue; throw "/api/status never answered" }
$r = Invoke-WebRequest "http://127.0.0.1:$Port/static/app.html" -UseBasicParsing
if ($r.StatusCode -ne 200) { throw "/static/app.html returned $($r.StatusCode)" }
$r = Invoke-WebRequest "http://127.0.0.1:$Port/onboarding" -UseBasicParsing -Headers (Tok)
if ($r.Content -notmatch "Set up Tandem") { throw "onboarding page content missing" }
# the app window (built-in engine) loads the app
$env:QT_QPA_PLATFORM = "offscreen"
$w = & "$App\tandem.com" window "http://127.0.0.1:$Port/onboarding" --selftest 2>&1 | Out-String
Remove-Item Env:QT_QPA_PLATFORM
if ($w -notmatch '"ok": true') { Write-Host $w; throw "the app window did not load the app" }
# the kill switch without SIGUSR1: engage from another process, check the daemon sees it, release
& "$App\tandem.com" kill
Start-Sleep -Milliseconds 500
if (-not (Invoke-RestMethod "http://127.0.0.1:$Port/api/status" -Headers (Tok)).killed) { throw "kill switch not seen by the daemon" }
& "$App\tandem.com" kill --release
& "$App\tandem.com" stop --port $Port   # this daemon listens on $Port, not the configured default
if (-not $p.WaitForExit(15000)) { Stop-Process -Id $p.Id -Force; throw "still running 15 s after tandem stop" }
Write-Host "SMOKE OK (exit $($p.ExitCode))"
Remove-Item -Recurse -Force $env:TANDEM_HOME -ErrorAction SilentlyContinue
Remove-Item Env:TANDEM_HOME

Write-Host "== Portable zip"
$Zip = "$Build\Tandem-$Version-windows-x64-portable.zip"
Remove-Item -Force $Zip -ErrorAction SilentlyContinue
Compress-Archive -Path $App -DestinationPath $Zip
(Get-FileHash -Algorithm SHA256 $Zip).Hash.ToLower() + "  " + (Split-Path $Zip -Leaf) | Out-File -Encoding ascii "$Zip.sha256"

Write-Host "== Installer (Inno Setup)"
$Iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
          "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Iscc) { Write-Warning "Inno Setup 6 not found: built the portable zip only."; exit 0 }
$env:TANDEM_VERSION = $Version
& $Iscc /Q packaging\windows\tandem.iss
if ($LASTEXITCODE) { throw "Inno Setup failed" }
$Setup = "$Build\Tandem-$Version-windows-x64-setup.exe"
(Get-FileHash -Algorithm SHA256 $Setup).Hash.ToLower() + "  " + (Split-Path $Setup -Leaf) | Out-File -Encoding ascii "$Setup.sha256"
Get-ChildItem "$Build\Tandem-$Version-*" | Format-Table Name, Length
