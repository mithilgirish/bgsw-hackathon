$ErrorActionPreference = 'Stop'
$HadoopRoot = Split-Path -Parent $PSScriptRoot
$ComposeArgs = @('--project-directory', $HadoopRoot, '-f', (Join-Path $HadoopRoot 'docker-compose.yml'))
$DockerCli = (Get-Command docker.exe -ErrorAction SilentlyContinue).Source
if (-not $DockerCli) {
    $DockerCli = @(
        "$env:LOCALAPPDATA/Programs/DockerDesktop/resources/bin/docker.exe"
        "$env:ProgramFiles/Docker/Docker/resources/bin/docker.exe"
    ) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if (-not $DockerCli) { throw 'Docker Desktop CLI was not found.' }

function Invoke-HadoopCompose {
    & $DockerCli compose @ComposeArgs @args
    if ($LASTEXITCODE -ne 0) { throw "docker compose $($args -join ' ') failed ($LASTEXITCODE)" }
}
