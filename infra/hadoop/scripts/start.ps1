param([switch]$Live)

. "$PSScriptRoot/common.ps1"

if (-not (Test-Path -LiteralPath (Join-Path $HadoopRoot '.env'))) {
    throw 'Create infra/hadoop/.env from .env.example and set LOGPULSE_TOKEN first.'
}
if ($Live) {
    Invoke-HadoopCompose up -d
} else {
    Invoke-HadoopCompose --profile mock up -d
}
$deadline = (Get-Date).AddMinutes(3)
do {
    $nodes = & $DockerCli compose @ComposeArgs exec -T resourcemanager yarn node -list 2>&1
    $safe = & $DockerCli compose @ComposeArgs exec -T namenode hdfs dfsadmin -safemode get 2>&1
    if (($nodes | Where-Object { $_ -match '\bnm[12]:\d+\s+RUNNING\b' }).Count -eq 2 -and
        ($safe -join ' ') -match 'Safe mode is OFF') {
        $hdfs = & $DockerCli compose @ComposeArgs exec -T namenode hdfs dfsadmin -report 2>&1
        if (($hdfs -join ' ') -match 'Live datanodes \(1\)') {
            Invoke-HadoopCompose exec -T namenode hdfs dfs -mkdir -p /tmp
            Write-Host 'HDFS has one live DataNode and both NodeManagers are RUNNING.'
            return
        }
    }
    Start-Sleep -Seconds 3
} while ((Get-Date) -lt $deadline)
throw 'HDFS or YARN did not become ready. Check docker compose ps and logs in infra/hadoop.'
