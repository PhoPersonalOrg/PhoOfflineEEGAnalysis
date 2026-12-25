#Requires -Version 5.1
<#
.SYNOPSIS
  Start pho-behavioral-server and pho-behavioral-mcp if they are not already healthy.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\launch_behavioral_servers.ps1
#>
[CmdletBinding()]
param(
  [int]$DataPort = 8770,
  [int]$McpPort = 8765,
  [int]$HealthTimeoutSec = 90
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ActiveDevRoot = (Resolve-Path (Join-Path $RepoRoot "..")).Path
$DataRoot = Join-Path $ActiveDevRoot "pho-behavioral-server"
$McpRoot = Join-Path $ActiveDevRoot "pho-behavioral-mcp"
$LogDir = Join-Path $env:TEMP "pho_behavioral_servers"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Test-HttpOk([string]$Url) {
  try {
    $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
    return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500)
  } catch {
    $code = $null
    if ($_.Exception.Response) {
      $code = [int]$_.Exception.Response.StatusCode
    }
    # Streamable HTTP MCP returns 406 to a bare GET; that still means the server is up.
    return ($code -ge 200 -and $code -lt 500)
  }
}

function Wait-HttpOk([string]$Url, [int]$TimeoutSec) {
  $deadline = (Get-Date).AddSeconds($TimeoutSec)
  while ((Get-Date) -lt $deadline) {
    if (Test-HttpOk $Url) { return }
    Start-Sleep -Seconds 1
  }
  throw "Timed out waiting for $Url"
}

function Start-UvProcess([string]$Project, [string[]]$UvArgs, [string]$OutLog, [string]$ErrLog) {
  $uv = (Get-Command uv -ErrorAction Stop).Source
  Start-Process -FilePath $uv -ArgumentList $UvArgs -WorkingDirectory $Project -WindowStyle Hidden -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog | Out-Null
}

Write-Host "==> pho-behavioral-server on port $DataPort"
if (-not (Test-HttpOk "http://127.0.0.1:$DataPort/v1/health")) {
  Write-Host "starting data server from $DataRoot"
  Start-UvProcess -Project $DataRoot -UvArgs @("run", "pho-behavioral-server", "serve") -OutLog (Join-Path $LogDir "data.out.log") -ErrLog (Join-Path $LogDir "data.err.log")
  Wait-HttpOk "http://127.0.0.1:$DataPort/v1/health" $HealthTimeoutSec
} else {
  Write-Host "already healthy"
}

Write-Host "==> pho-behavioral-mcp on port $McpPort"
$mcpUrl = "http://127.0.0.1:$McpPort/mcp"
if (-not (Test-HttpOk $mcpUrl)) {
  Write-Host "starting MCP serve from $McpRoot"
  $env:PHO_BEHAVIORAL_SERVER_URL = "http://127.0.0.1:$DataPort"
  Start-UvProcess -Project $McpRoot -UvArgs @("run", "pho-behavioral-mcp", "serve") -OutLog (Join-Path $LogDir "mcp.out.log") -ErrLog (Join-Path $LogDir "mcp.err.log")
  Wait-HttpOk $mcpUrl $HealthTimeoutSec
} else {
  Write-Host "already healthy"
}

Write-Host "data: http://127.0.0.1:$DataPort/v1/health"
Write-Host "mcp:  $mcpUrl"
Write-Host "logs: $LogDir"
