# Real-Windows checks for the frozen app in build\dist\Tandem (run after build_windows.ps1, on a Windows machine or
# the windows-latest runner): managed llama.cpp installs, serves a model and stops; start at login registers, really
# starts Tandem through Task Scheduler (or the Run key), and unregisters.
#   powershell -ExecutionPolicy Bypass -File scripts\windows_integration.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
$App = (Resolve-Path "build\dist\Tandem").Path
$Cli = "$App\tandem.com"
$Home0 = $env:TANDEM_HOME

function Wait-Url($url, $seconds) {
  for ($i = 0; $i -lt $seconds * 2; $i++) {
    $tok = (Get-Content (Join-Path $(if ($env:TANDEM_HOME) { $env:TANDEM_HOME } else { Join-Path $env:APPDATA "Tandem" }) "token") -ErrorAction SilentlyContinue)
    try { return Invoke-RestMethod $url -TimeoutSec 2 -Headers @{ "X-Tandem-Token" = "$tok".Trim() } } catch { Start-Sleep -Milliseconds 500 }
  }
  return $null
}

# ---------- managed llama.cpp ----------
Write-Host "== llama.cpp: install, serve a tiny model, stop"
$env:TANDEM_HOME = Join-Path $env:TEMP ("tandem-llama-" + [guid]::NewGuid())
New-Item -ItemType Directory -Force -Path "$env:TANDEM_HOME\models" | Out-Null
$Model = "$env:TANDEM_HOME\models\stories260K.gguf"
# a 1 MB test model the llama.cpp project publishes for its own CI
Invoke-WebRequest "https://huggingface.co/ggml-org/models/resolve/main/tinyllamas/stories260K.gguf" -OutFile $Model -UseBasicParsing
$Port = 8090
@"
local:
  provider: llamacpp
  managed: true
  model: tiny
  gguf: $($Model -replace '\\', '/')
  base_url: http://127.0.0.1:$Port/v1
  port: $Port
  ctx: 256
"@ | Out-File -Encoding utf8 "$env:TANDEM_HOME\tandem.yaml"
& $Cli llama install
if ($LASTEXITCODE) { throw "tandem llama install failed" }
& $Cli llama start
if ($LASTEXITCODE) { throw "tandem llama start failed" }
$models = Wait-Url "http://127.0.0.1:$Port/v1/models" 60
if (-not $models) { Get-ChildItem "$env:TANDEM_HOME" -Recurse -Filter *.log | Get-Content -Tail 40; throw "llama-server never answered" }
Write-Host "serving: $(($models.data | ForEach-Object { $_.id }) -join ', ')"
$body = @{ model = "tiny"; messages = @(@{ role = "user"; content = "Once upon a time" }); max_tokens = 8 } | ConvertTo-Json -Depth 4
$r = Invoke-RestMethod "http://127.0.0.1:$Port/v1/chat/completions" -Method Post -ContentType "application/json" -Body $body
if (-not $r.choices) { throw "no completion from llama-server" }
& $Cli llama status
& $Cli llama stop
if ($LASTEXITCODE) { throw "tandem llama stop failed" }
Start-Sleep -Seconds 1
if (Wait-Url "http://127.0.0.1:$Port/v1/models" 3) { throw "llama-server still answering after tandem llama stop" }
if (Get-Process llama-server -ErrorAction SilentlyContinue) { throw "a llama-server process is left after tandem llama stop" }
Write-Host "LLAMA OK"
Remove-Item -Recurse -Force $env:TANDEM_HOME -ErrorAction SilentlyContinue

# ---------- start at login ----------
Write-Host "== start at login: register, start the way Windows does at sign-in, unregister"
# what runs at sign-in has no TANDEM_HOME, so this uses the normal %APPDATA%\Tandem and port 7777
Remove-Item Env:TANDEM_HOME -ErrorAction SilentlyContinue
$out = & $Cli service install
Write-Host $out
$st = & $Cli service status
Write-Host "status: $st"
if ($st -match "Task Scheduler") {
  schtasks /Query /TN Tandem /V /FO LIST | Select-String "Task To Run|Logon Mode|Schedule Type"
  schtasks /Run /TN Tandem | Out-Null   # run the logon task now, exactly as registered
} elseif ($st -match "Run key") {
  $cmd = (Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run").Tandem
  Write-Host "Run key: $cmd"
  Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "start", '""', $cmd -WindowStyle Hidden
} else { throw "service install did not register anything: $st" }
$s = Wait-Url "http://127.0.0.1:7777/api/status" 60
if (-not $s -or -not $s.daemon) { throw "Tandem did not start from the start-at-login entry" }
Write-Host "started at 'sign-in': daemon=$($s.daemon)"
& $Cli stop --port 7777
if (Wait-Url "http://127.0.0.1:7777/api/status" 3) { Start-Sleep -Seconds 5 }
if (Wait-Url "http://127.0.0.1:7777/api/status" 2) { throw "Tandem still running after tandem stop" }
& $Cli service uninstall
$st = & $Cli service status
if ($st -notmatch "not installed") { throw "still registered after service uninstall: $st" }
Write-Host "LOGIN OK"
if ($Home0) { $env:TANDEM_HOME = $Home0 }
