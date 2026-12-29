# Forced OpenSSH command on the Windows Docker Desktop host for wechat-bot (AstrBot Pad).
# Pulls the GHCR release image and deploys it as the standalone container "wechat-bot".
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

if ($env:USERNAME -ine 'coco') { throw 'Unexpected deployment account.' }
$command = $env:SSH_ORIGINAL_COMMAND
if ($command -cmatch '^deploy ([0-9a-f]{40})\z') {
    $revision = $Matches[1]
    $image = "wechat-bot:$revision"
} else {
    throw 'Expected deploy followed by a full Git revision.'
}

$base = Join-Path $env:USERPROFILE 'zhisuan-services\apps\wechat-bot'
$deployDir = Join-Path $base 'deploy'
$stateFile = Join-Path $deployDir 'current-release'
$deployEnv = Join-Path $deployDir '.env'
$containerName = 'wechat-bot'
$backupName = 'wechat-bot.before-deploy'
$volumeName = 'zhisuan_wechat_bot_data'
$networkName = 'zhisuan-local'
$healthUrl = 'http://127.0.0.1:6185/'

[IO.Directory]::CreateDirectory($deployDir) | Out-Null

function Invoke-Docker {
    & docker.exe @args
    if ($LASTEXITCODE -ne 0) { throw "Docker command failed ($LASTEXITCODE)." }
}

function Get-DockerOutput {
    $output = & docker.exe @args
    if ($LASTEXITCODE -ne 0) { throw "Docker command failed ($LASTEXITCODE)." }
    return (($output | Out-String).Trim())
}

function Get-Container([string]$name) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $raw = & docker.exe container inspect $name 2>$null
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($code -ne 0 -or -not $raw) { return $null }
    return @(($raw | Out-String) | ConvertFrom-Json)[0]
}

function Get-Image([string]$ref) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $raw = & docker.exe image inspect $ref 2>$null
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($code -ne 0 -or -not $raw) { return $null }
    return @(($raw | Out-String) | ConvertFrom-Json)[0]
}

function Wait-Healthy {
    for ($attempt = 0; $attempt -lt 90; $attempt++) {
        $state = Get-Container $containerName
        if (-not $state) {
            throw 'Container disappeared during the health check.'
        }
        if (-not $state.State.Running) {
            throw "Container did not stay running ($($state.State.Status))."
        }
        try {
            $resp = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 3
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400) { return }
        } catch {}
        Start-Sleep -Seconds 1
    }
    throw 'The release failed its health check.'
}

$lock = [IO.File]::Open((Join-Path $deployDir 'deploy.lock'), 'OpenOrCreate', 'Write', 'None')
try {
    $reference = "ghcr.io/shuaileilu/wechat-bot:$revision"
    $endpoint = Get-DockerOutput context inspect --format '{{.Endpoints.docker.Host}}'
    $directory = Join-Path $env:TEMP ('wechat-bot-docker-' + [guid]::NewGuid().ToString('N'))
    [IO.Directory]::CreateDirectory($directory) | Out-Null
    try {
        # Explicit empty GHCR entry pulls anonymously without the interactive credential helper.
        [IO.File]::WriteAllText((Join-Path $directory 'config.json'), '{"auths":{"ghcr.io":{"auth":""}}}')
        $null = Invoke-Docker --config $directory --host $endpoint image pull $reference
    } finally {
        Remove-Item -LiteralPath $directory -Recurse -Force -ErrorAction SilentlyContinue
    }

    $imageInfo = Get-Image $reference
    $revisionLabel = $null
    if ($imageInfo -and $imageInfo.Config.Labels) {
        $revisionLabel = $imageInfo.Config.Labels.'org.opencontainers.image.revision'
    }
    if ($revisionLabel -cne $revision) {
        throw 'Registry image label does not match the requested Git revision.'
    }
    $null = Invoke-Docker image tag $reference $image

    $existing = Get-Container $containerName
    $previousRevision = $null
    if ($existing) {
        $previousRevision = $existing.Config.Labels.'org.opencontainers.image.revision'
        if (-not $previousRevision -and $existing.Config.Image -cmatch '^wechat-bot:([0-9a-f]{40})\z') {
            $previousRevision = $Matches[1]
        }
        if ($previousRevision -cnotmatch '^[0-9a-f]{40}\z') {
            $previousRevision = $null
        }
    }

    if ($existing -and $previousRevision -ceq $revision) {
        Wait-Healthy
        Write-Output "wechat-bot:$revision is healthy."
        exit 0
    }

    $backupPattern = '^/' + [regex]::Escape($backupName) + '$'
    $backups = Get-DockerOutput container ls --all --quiet --filter "name=$backupPattern"
    if ($backups) {
        throw 'There is a backup container from an earlier deployment.'
    }

    $envArgs = @()
    if (Test-Path -LiteralPath $deployEnv -PathType Leaf) {
        $envArgs = @('--env-file', $deployEnv)
    }

    $createArgs = @(
        'create', '--pull', 'never', '--name', $containerName, '--restart', 'unless-stopped',
        '--user', '1000:1000',
        '--publish', '127.0.0.1:6185:6185',
        '--mount', "type=volume,source=$volumeName,target=/AstrBot/data",
        '--network', $networkName,
        '--add-host', 'host.docker.internal:host-gateway',
        '--env', 'TZ=Asia/Shanghai',
        '--env', 'PYTHONDONTWRITEBYTECODE=1',
        '--env', 'HOME=/AstrBot/data',
        '--env', 'ASTRBOT_DASHBOARD_HOST=0.0.0.0',
        '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true',
        '--log-driver', 'json-file', '--log-opt', 'max-file=3', '--log-opt', 'max-size=10m'
    )
    if ($envArgs.Count -gt 0) {
        $createArgs += $envArgs
    }
    $createArgs += $image

    $created = $null
    try {
        if ($existing) {
            $null = Invoke-Docker stop $existing.Id
            $null = Invoke-Docker rename $existing.Id $backupName
        }
        $created = Get-DockerOutput @createArgs
        $null = Invoke-Docker start $created
        Wait-Healthy
    } catch {
        $failure = $_
        $rolledBack = $false
        if ($created) {
            $previous = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            try {
                & docker.exe rm --force $created 2>$null | Out-Null
            } finally {
                $ErrorActionPreference = $previous
            }
        }
        if ($existing) {
            try {
                $null = Invoke-Docker rename $existing.Id $containerName
                $null = Invoke-Docker start $existing.Id
                Wait-Healthy
                $rolledBack = $true
            } catch {
                throw "Deployment failed and rollback also failed: $failure; $_"
            }
        }
        if ($rolledBack) {
            throw "Deployment failed and wechat-bot:$previousRevision was restored. $failure"
        }
        throw "Deployment failed. $failure"
    }

    if ($existing) {
        $null = Invoke-Docker rm $existing.Id
    }
    [IO.File]::WriteAllText($stateFile, "$revision`n")
    Write-Output "Deployed wechat-bot:$revision to $containerName. Health check passed."
} finally {
    $lock.Dispose()
}
