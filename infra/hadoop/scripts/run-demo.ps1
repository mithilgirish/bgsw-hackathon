param([switch]$Fault)

. "$PSScriptRoot/common.ps1"

$app = $null
$target = $null
$job = Start-Job -ArgumentList $HadoopRoot, $DockerCli -ScriptBlock {
    param($Root, $Cli)
    Set-Location -LiteralPath $Root
    & $Cli compose exec -T resourcemanager /bin/bash /demo/hadoop.sh sleepjob 2>&1 |
        ForEach-Object { "$_" }
    if ($LASTEXITCODE -ne 0) { throw "SleepJob failed ($LASTEXITCODE)" }
}

try {
    $deadline = (Get-Date).AddMinutes(2)
    do {
        $output = (Receive-Job $job -Keep) -join "\n"
        if ($output -match 'Submitted application (application_\d+_\d+)') {
            $app = $Matches[1]
            break
        }
        if ($job.State -ne 'Running') { throw "No submitted application found. $output" }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    if (-not $app) { throw 'Timed out waiting for a submitted application.' }
    Write-Host "Submitted $app"

    if ($Fault) {
        $deadline = (Get-Date).AddSeconds(90)
        do {
            $target = Invoke-HadoopCompose exec -T sender python /demo/inspect_logs.py target $app |
                ConvertFrom-Json
            if ($target) { break }
            Start-Sleep -Seconds 2
        } while ($job.State -eq 'Running' -and (Get-Date) -lt $deadline)
        if (-not $target) { throw 'No running, reporting task found on a worker separate from the ApplicationMaster.' }
        Write-Host "Pausing $($target.node) for 130s. Task $($target.attempt), ApplicationMaster on $($target.master)."
        try {
            Invoke-HadoopCompose pause $target.node
            Start-Sleep -Seconds 130
        } finally {
            Invoke-HadoopCompose unpause $target.node
        }
    }

    Wait-Job $job -Timeout 540 | Out-Null
    if ($job.State -eq 'Running') { throw "SleepJob $app did not finish within its deadline." }
    $jobOutput = Receive-Job $job -Keep -ErrorAction Continue
    $jobOutput | Write-Host
    if (-not $Fault -and $job.State -ne 'Completed') { throw 'Normal Hadoop job failed.' }

    # The client can exit before the ApplicationMaster writes its shutdown lines.
    Start-Sleep -Seconds 10
    $verifyArgs = @('exec', '-T', 'sender', 'python', '/demo/inspect_logs.py', 'verify', $app)
    if ($target) { $verifyArgs += @('--attempt', $target.attempt) }
    $paths = Invoke-HadoopCompose @verifyArgs | ConvertFrom-Json
    $kind = if ($Fault) { 'fault' } else { 'normal' }
    $destination = Join-Path $HadoopRoot "samples/$kind/$app"
    New-Item -ItemType Directory -Path $destination -Force | Out-Null
    foreach ($path in $paths) {
        $container = ($path -split '/')[-2]
        Invoke-HadoopCompose cp "sender:$path" (Join-Path $destination "$container.log")
    }
    Write-Host "Verified syslogs saved to $destination. Review them for private information before staging."
} finally {
    if ($job.State -eq 'Running') { Stop-Job $job }
    Remove-Job $job
}
