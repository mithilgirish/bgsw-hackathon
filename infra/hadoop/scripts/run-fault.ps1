. "$PSScriptRoot/common.ps1"

function Wait-Workers {
    $deadline = (Get-Date).AddSeconds(95)
    do {
        $nodes = & $DockerCli compose @ComposeArgs exec -T resourcemanager yarn node -list 2>&1
        if (($nodes | Where-Object { $_ -match '\bnm[12]:\d+\s+RUNNING\b' }).Count -eq 2) { return }
        Start-Sleep -Seconds 3
    } while ((Get-Date) -lt $deadline)
    throw 'Both NodeManagers must register with the ResourceManager.'
}

$active = Invoke-HadoopCompose exec -T resourcemanager yarn application -list -appStates NEW,NEW_SAVING,SUBMITTED,ACCEPTED,RUNNING
if (($active -join ' ') -match 'application_\d+_\d+\s') {
    throw 'Wait for existing YARN jobs to finish before restarting the ResourceManager for the fault demo.'
}

try {
    $env:HADOOP_FAULT_DEMO = 'true'
    Invoke-HadoopCompose up -d --no-deps resourcemanager
    Wait-Workers
    & "$PSScriptRoot/run-demo.ps1" -Fault
} finally {
    $env:HADOOP_FAULT_DEMO = 'false'
    Invoke-HadoopCompose up -d --no-deps resourcemanager
    Wait-Workers
}
