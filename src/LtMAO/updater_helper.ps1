param(
    [Parameter(Mandatory = $true)][string]$ManifestPath,
    [Parameter(Mandatory = $true)][string]$ReadyFile
)

$ErrorActionPreference = 'Stop'
$LogPath = Join-Path $env:TEMP 'LtMAO-updater.log'
$Undo = New-Object System.Collections.ArrayList
$RollbackFailed = $false
$root = $null
$stageRoot = $null
$backupRoot = $null
$manifest = $null
$markerPath = $null

function Write-UpdateLog([string]$Message) {
    $line = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
}

function Show-UpdateMessage([string]$Message, [bool]$IsError) {
    try {
        Add-Type -AssemblyName System.Windows.Forms
        $icon = if ($IsError) {
            [System.Windows.Forms.MessageBoxIcon]::Error
        } else {
            [System.Windows.Forms.MessageBoxIcon]::Information
        }
        [System.Windows.Forms.MessageBox]::Show(
            $Message, 'LtMAO-nxt updater',
            [System.Windows.Forms.MessageBoxButtons]::OK, $icon
        ) | Out-Null
    } catch {
        Write-UpdateLog "Could not display notification: $($_.Exception.Message)"
    }
}

function Resolve-InstallPath([string]$RelativePath, [string]$Root, [string]$RootPrefix) {
    if ([string]::IsNullOrWhiteSpace($RelativePath)) { throw 'Empty update path.' }
    $relative = $RelativePath.Replace('/', '\')
    $segments = $relative -split '\\'
    if (
        [System.IO.Path]::IsPathRooted($relative) -or
        $relative -match '^[A-Za-z]:' -or
        ($segments -contains '..') -or ($segments -contains '.') -or
        ($segments -contains '')
    ) { throw "Unsafe update path: $RelativePath" }
    if ($segments[0].Equals('pref', [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "The updater is not allowed to modify pref: $RelativePath"
    }
    $destination = [System.IO.Path]::GetFullPath((Join-Path $Root $relative))
    if (-not $destination.StartsWith($RootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Update path escapes the installation directory: $RelativePath"
    }
    return $destination
}

function Start-LtMAO([string]$Root, [string]$ReadyFile = '') {
    $pythonw = Join-Path $Root 'cpy\pythonw.exe'
    $gui = Join-Path $Root 'src\gui.py'
    if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) { throw "Bundled Python is missing: $pythonw" }
    if (-not (Test-Path -LiteralPath $gui -PathType Leaf)) { throw "GUI entry point is missing: $gui" }
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $pythonw
    $startInfo.Arguments = '"' + $gui + '"'
    $startInfo.WorkingDirectory = $Root
    $startInfo.UseShellExecute = $false
    if (-not [string]::IsNullOrWhiteSpace($ReadyFile)) {
        $startInfo.EnvironmentVariables['LTMAO_UPDATE_READY_FILE'] = $ReadyFile
    }
    return [System.Diagnostics.Process]::Start($startInfo)
}

function Restore-PreviousFiles([string]$BackupRoot) {
    $script:RollbackFailed = $false
    for ($index = $script:Undo.Count - 1; $index -ge 0; $index--) {
        $item = $script:Undo[$index]
        try {
            if ($item.HadOriginal) {
                if (-not (Test-Path -LiteralPath $item.Backup -PathType Leaf)) { throw "Backup missing: $($item.Backup)" }
                if (Test-Path -LiteralPath $item.Destination -PathType Leaf) {
                    Remove-Item -LiteralPath $item.Destination -Force
                }
                $parent = [System.IO.Path]::GetDirectoryName($item.Destination)
                New-Item -ItemType Directory -Path $parent -Force | Out-Null
                Copy-Item -LiteralPath $item.Backup -Destination $item.Destination -Force
            } elseif (Test-Path -LiteralPath $item.Destination -PathType Leaf) {
                Remove-Item -LiteralPath $item.Destination -Force
            }
        } catch {
            $script:RollbackFailed = $true
            Write-UpdateLog "ROLLBACK ERROR for $($item.Destination): $($_.Exception.Message)"
        }
    }
    return -not $script:RollbackFailed
}

try {
    Write-UpdateLog "PowerShell helper script entered. PID=$PID; ManifestPath=$ManifestPath; ReadyFile=$ReadyFile"
    if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) { throw "Manifest not found: $ManifestPath" }
    $manifest = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $manifestFullPath = [System.IO.Path]::GetFullPath($ManifestPath)
    $root = [System.IO.Path]::GetFullPath([string]$manifest.InstallRoot)
    $rootPrefix = $root.TrimEnd('\') + '\'
    $stageRoot = [System.IO.Path]::GetFullPath([string]$manifest.StageRoot)
    if ($manifestFullPath -ne [System.IO.Path]::GetFullPath((Join-Path $stageRoot 'manifest.json'))) {
        throw 'Manifest does not belong to the declared staging directory.'
    }
    if ([string]::IsNullOrWhiteSpace([string]$manifest.TargetCommit)) { throw 'Manifest has no target commit.' }
    $markerPath = [System.IO.Path]::GetFullPath([string]$manifest.FailureMarker)
    $tempPrefix = [System.IO.Path]::GetFullPath($env:TEMP).TrimEnd('\') + '\'
    if (-not $markerPath.StartsWith($tempPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw 'The failure marker must be inside the system temporary directory.'
    }
    $newRoot = Join-Path $stageRoot 'new'
    $backupRoot = Join-Path $stageRoot 'backup'
    New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null

    Write-UpdateLog "Preparing update to version $($manifest.TargetVersion) in $root"

    # Acknowledge the helper before the GUI exits. Parse/manifest failures leave the GUI untouched.
    Set-Content -LiteralPath $ReadyFile -Value 'ready' -Encoding ASCII

    # The old Python process must exit before any loaded DLL/runtime files are replaced.
    $parentProcess = Get-Process -Id ([int]$manifest.ParentPid) -ErrorAction SilentlyContinue
    if ($null -ne $parentProcess) {
        Write-UpdateLog "Waiting for LtMAO process $($manifest.ParentPid) to exit."
        $parentProcess.WaitForExit()
    }

    # Remove tracked obsolete files first, backing up every file before deletion.
    foreach ($relativePath in @($manifest.DeleteFiles)) {
        $destination = Resolve-InstallPath ([string]$relativePath) $root $rootPrefix
        if (Test-Path -LiteralPath $destination -PathType Leaf) {
            $backupPath = Join-Path $backupRoot ([string]$relativePath).Replace('/', '\')
            $backupParent = [System.IO.Path]::GetDirectoryName($backupPath)
            New-Item -ItemType Directory -Path $backupParent -Force | Out-Null
            Copy-Item -LiteralPath $destination -Destination $backupPath -Force
            [void]$Undo.Add([pscustomobject]@{ Destination = $destination; Backup = $backupPath; HadOriginal = $true })
            Remove-Item -LiteralPath $destination -Force
        }
    }

    # Remove empty directories left behind by tracked files deleted above.
    foreach ($relativePath in @($manifest.DeleteFiles | Sort-Object Length -Descending)) {
        $directory = [System.IO.Path]::GetDirectoryName(
            (Resolve-InstallPath ([string]$relativePath) $root $rootPrefix)
        )
        while ($directory -and $directory.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            if ((Test-Path -LiteralPath $directory -PathType Container) -and
                -not (Get-ChildItem -LiteralPath $directory -Force | Select-Object -First 1)) {
                Remove-Item -LiteralPath $directory -Force
                $directory = [System.IO.Path]::GetDirectoryName($directory)
            } else {
                break
            }
        }
    }

    foreach ($relativePath in @($manifest.NewFiles)) {
        $relative = [string]$relativePath
        $destination = Resolve-InstallPath $relative $root $rootPrefix
        $source = Resolve-InstallPath $relative $newRoot ([System.IO.Path]::GetFullPath($newRoot).TrimEnd('\') + '\')
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Staged file is missing: $relative" }
        if (Test-Path -LiteralPath $destination -PathType Container) { throw "Directory conflicts with update file: $relative" }

        $hadOriginal = Test-Path -LiteralPath $destination -PathType Leaf
        $backupPath = Join-Path $backupRoot $relative.Replace('/', '\')
        if ($hadOriginal) {
            $backupParent = [System.IO.Path]::GetDirectoryName($backupPath)
            New-Item -ItemType Directory -Path $backupParent -Force | Out-Null
            Copy-Item -LiteralPath $destination -Destination $backupPath -Force
        }
        [void]$Undo.Add([pscustomobject]@{ Destination = $destination; Backup = $backupPath; HadOriginal = $hadOriginal })
        $destinationParent = [System.IO.Path]::GetDirectoryName($destination)
        New-Item -ItemType Directory -Path $destinationParent -Force | Out-Null
        Copy-Item -LiteralPath $source -Destination $destination -Force
    }

    # A complete installation must still contain the launcher and GUI entry point.
    if (-not (Test-Path -LiteralPath (Join-Path $root 'cpy\pythonw.exe') -PathType Leaf)) {
        throw 'Updated bundled Python is missing.'
    }
    if (-not (Test-Path -LiteralPath (Join-Path $root 'src\gui.py') -PathType Leaf)) {
        throw 'Updated GUI entry point is missing.'
    }

    $appReadyFile = Join-Path $stageRoot 'app-ready'
    if (Test-Path -LiteralPath $appReadyFile) { Remove-Item -LiteralPath $appReadyFile -Force }
    $newProcess = Start-LtMAO $root $appReadyFile
    if ($null -eq $newProcess) { throw 'Windows did not return a process for the updated LtMAO launch.' }

    # Do not discard the backup until the updated GUI confirms that its main
    # window was shown. If startup fails or hangs, stop it and roll back.
    $readyDeadline = (Get-Date).AddSeconds(45)
    while (-not (Test-Path -LiteralPath $appReadyFile -PathType Leaf)) {
        $newProcess.Refresh()
        if ($newProcess.HasExited) { throw 'Updated LtMAO exited before showing its main window.' }
        if ((Get-Date) -ge $readyDeadline) {
            try {
                $newProcess.Kill()
                $newProcess.WaitForExit(5000)
            } catch {
                Write-UpdateLog "Could not stop unresponsive updated process: $($_.Exception.Message)"
            }
            throw 'Updated LtMAO did not report that its main window was ready within 45 seconds.'
        }
        Start-Sleep -Milliseconds 200
    }
    Remove-Item -LiteralPath $appReadyFile -Force

    Write-UpdateLog "Update to version $($manifest.TargetVersion) completed successfully."
    if (Test-Path -LiteralPath $markerPath) { Remove-Item -LiteralPath $markerPath -Force }
    Remove-Item -LiteralPath $stageRoot -Recurse -Force
    exit 0
} catch {
    $failure = $_.Exception.Message
    Write-UpdateLog "UPDATE ERROR: $failure"
    if (-not [string]::IsNullOrWhiteSpace([string]$markerPath)) {
        try { Set-Content -LiteralPath $markerPath -Value $failure -Encoding UTF8 }
        catch { Write-UpdateLog "Could not write update failure marker: $($_.Exception.Message)" }
    }

    $rollbackSucceeded = Restore-PreviousFiles $backupRoot
    if ($rollbackSucceeded -and -not [string]::IsNullOrWhiteSpace([string]$root)) {
        Write-UpdateLog 'Rollback completed; restarting the previous installation.'
        try {
            $oldProcess = Start-LtMAO $root
            if ($null -eq $oldProcess) { throw 'Windows did not return a process for the restored LtMAO launch.' }
            if (-not [string]::IsNullOrWhiteSpace([string]$stageRoot) -and (Test-Path -LiteralPath $stageRoot)) {
                Remove-Item -LiteralPath $stageRoot -Recurse -Force
            }
            $nl = [Environment]::NewLine
            Show-UpdateMessage ("LtMAO-nxt could not install the update and has restored the previous version." + $nl + $nl + $failure + $nl + $nl + "Details: $LogPath") $true
        } catch {
            Write-UpdateLog "Could not restart restored installation: $($_.Exception.Message)"
            Show-UpdateMessage ("The update failed and the previous installation was restored, but LtMAO-nxt could not be restarted automatically." + [Environment]::NewLine + "Details: $LogPath") $true
        }
    } else {
        Write-UpdateLog "ROLLBACK INCOMPLETE. Backup retained at: $backupRoot"
        $nl = [Environment]::NewLine
        Show-UpdateMessage ("The update failed and rollback was incomplete. Backup retained at:" + $nl + $backupRoot + $nl + $nl + "Do not delete it until the installation has been repaired." + $nl + $nl + "Details: $LogPath") $true
    }
}
