$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$llmPython = Join-Path $root '.venv\Scripts\python.exe'
$backendPython = Join-Path $root '.venv-ocr\Scripts\python.exe'
$node = Join-Path $root 'tools\node\node.exe'
$runDir = Join-Path $root '.run'

New-Item -ItemType Directory -Force -Path $runDir | Out-Null

$llm = Start-Process -FilePath $llmPython -ArgumentList 'backend\local_llm_server.py', '--preload', 'qwen2.5-vl-3b-instruct' `
  -WorkingDirectory $root -WindowStyle Hidden -PassThru `
  -RedirectStandardOutput (Join-Path $runDir 'tree_llm.out.log') `
  -RedirectStandardError (Join-Path $runDir 'tree_llm.err.log')

$backend = Start-Process -FilePath $backendPython -ArgumentList 'app.py', '--no-whisper' `
  -WorkingDirectory (Join-Path $root 'backend') -WindowStyle Hidden -PassThru `
  -RedirectStandardOutput (Join-Path $runDir 'tree_backend.out.log') `
  -RedirectStandardError (Join-Path $runDir 'tree_backend.err.log')

$ui = Start-Process -FilePath $node -ArgumentList 'detection-frontend\server.mjs' `
  -WorkingDirectory $root -WindowStyle Hidden -PassThru `
  -RedirectStandardOutput (Join-Path $runDir 'tree_ui.out.log') `
  -RedirectStandardError (Join-Path $runDir 'tree_ui.err.log')

@{ llm = $llm.Id; backend = $backend.Id; tree_ui = $ui.Id } |
  ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $runDir 'tree_pids.json')

Start-Sleep -Seconds 3
Write-Host "Detection Tree UI: http://127.0.0.1:5174/"
Write-Host "Detection Backend: http://127.0.0.1:5000/api/health"
Write-Host "Local VLM Server:  http://127.0.0.1:11434/health"
