$ErrorActionPreference = "Stop"

function Test-LocalPort {
    param([int]$Port)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        $connected = $async.AsyncWaitHandle.WaitOne(200, $false)
        if ($connected) {
            $client.EndConnect($async)
            return $true
        }
        return $false
    }
    catch {
        return $false
    }
    finally {
        $client.Close()
    }
}

$root = $PSScriptRoot
$backendDir = Join-Path $root "backend"
$frontendDir = Join-Path $root "frontend"

if (-not (Test-LocalPort -Port 8000)) {
    Start-Process powershell.exe -WindowStyle Minimized -WorkingDirectory $backendDir -ArgumentList @(
        "-NoExit",
        "-Command",
        "`$Host.UI.RawUI.WindowTitle='ARPDex-后端'; uv run uvicorn arpdex.api.main:create_app --factory --host 127.0.0.1 --port 8000"
    ) | Out-Null
}

if (-not (Test-LocalPort -Port 5173)) {
    Start-Process powershell.exe -WindowStyle Minimized -WorkingDirectory $frontendDir -ArgumentList @(
        "-NoExit",
        "-Command",
        "`$Host.UI.RawUI.WindowTitle='ARPDex-前端'; pnpm dev --host 127.0.0.1 --port 5173"
    ) | Out-Null
}

$deadline = (Get-Date).AddSeconds(25)
while ((Get-Date) -lt $deadline) {
    if ((Test-LocalPort -Port 8000) -and (Test-LocalPort -Port 5173)) {
        break
    }
    Start-Sleep -Milliseconds 500
}

Start-Process "http://127.0.0.1:5173"
