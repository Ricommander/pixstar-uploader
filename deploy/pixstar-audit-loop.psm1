function Assert-PixstarAuditTestConsistency {
    [CmdletBinding()]
    param([Parameter(Mandatory = $true)][string]$AgentOutput)

    if ($AgentOutput -match '(?im)^\s*REQUIREMENT_TEST_CONFLICT:') {
        throw "The audit reported a test contradicting a requirement; review audit-agent.log and correct the test against the requirement."
    }
}

function Invoke-PixstarValidatedRepair {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][scriptblock]$PrepareTests,
        [Parameter(Mandatory = $true)][scriptblock]$RunRedTests,
        [Parameter(Mandatory = $true)][scriptblock]$Repair,
        [Parameter(Mandatory = $true)][scriptblock]$RunQualityGates
    )

    $plan = & $PrepareTests
    if ($null -eq $plan -or $null -eq $plan.Tests) {
        throw "The audit returned no regression test plan."
    }
    $tests = @($plan.Tests)
    if ($tests.Count -eq 0) {
        return [pscustomobject]@{ Repaired = $false; Tests = @() }
    }
    $red = & $RunRedTests $tests
    if ($null -eq $red -or $null -eq $red.ExitCode -or
        [int]$red.ExitCode -ne 1 -or [string]$red.Output -notmatch '(?m)^FAILED\b') {
        throw "Regression tests must fail before implementation with a test failure, not a collection error."
    }
    $repairResult = & $Repair
    if ($null -eq $repairResult -or $null -eq $repairResult.ExitCode -or
        [int]$repairResult.ExitCode -ne 0) {
        throw "The repair agent failed."
    }
    $qualityResult = & $RunQualityGates
    if ($null -eq $qualityResult -or $null -eq $qualityResult.ExitCode -or
        [int]$qualityResult.ExitCode -ne 0) {
        throw "Required quality gates failed: $($qualityResult.Output)"
    }
    return [pscustomobject]@{ Repaired = $true; Tests = $tests }
}

function Get-PixstarRepositoryManifest {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$RepositoryPath,
        [Parameter(Mandatory = $true)][string]$GitExecutable
    )

    $repository = (Resolve-Path -LiteralPath $RepositoryPath).Path
    $files = @(
        & $GitExecutable -C $repository -c core.quotepath=false `
            ls-files --cached --others --exclude-standard 2>&1
    )
    if ($LASTEXITCODE -ne 0) {
        throw "Could not inspect repository files: $files"
    }
    if (Test-Path -LiteralPath (Join-Path $repository "config.yaml") `
            -PathType Leaf) {
        $files += "config.yaml"
    }

    $manifest = @{}
    foreach ($relative in @($files | Sort-Object -Unique)) {
        $normalized = ([string]$relative).Replace("\", "/")
        if ($normalized -notmatch '^[A-Za-z0-9_./-]+$' -or
            $normalized -match '(^|/)\.\.(/|$)') {
            throw "Unsupported repository path in audit manifest: $normalized"
        }
        $path = Join-Path $repository ($normalized.Replace("/", "\"))
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
            throw "Repository file is missing: $normalized"
        }
        $item = Get-Item -LiteralPath $path -Force
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Repository file is a symlink: $normalized"
        }
        $manifest[$normalized] = (Get-FileHash -LiteralPath $path `
            -Algorithm SHA256).Hash
    }
    return $manifest
}

function Assert-PixstarAuditAgentChanges {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$RepositoryPath,
        [Parameter(Mandatory = $true)][string]$GitExecutable,
        [Parameter(Mandatory = $true)][hashtable]$BeforeManifest
    )

    $afterManifest = Get-PixstarRepositoryManifest `
        -RepositoryPath $RepositoryPath -GitExecutable $GitExecutable
    foreach ($path in $BeforeManifest.Keys) {
        if (-not $afterManifest.ContainsKey($path) -or
            $afterManifest[$path] -ne $BeforeManifest[$path]) {
            throw "Agent changed a protected path: $path"
        }
    }
    $newTests = @(
        $afterManifest.Keys |
            Where-Object { -not $BeforeManifest.ContainsKey($_) } |
            Sort-Object
    )
    foreach ($path in $newTests) {
        if ($path -notmatch '^tests/test_[A-Za-z0-9_-]+\.py$') {
            throw "Agent changed a protected path: $path"
        }
    }
    return $newTests
}

function New-PixstarAgentWorktree {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$RepositoryPath,
        [Parameter(Mandatory = $true)][string]$DestinationPath,
        [Parameter(Mandatory = $true)][string]$GitExecutable
    )

    $repository = (Resolve-Path -LiteralPath $RepositoryPath).Path
    if (Test-Path -LiteralPath $DestinationPath) {
        throw "The isolated agent worktree already exists: $DestinationPath"
    }
    New-Item -ItemType Directory -Path (Split-Path $DestinationPath -Parent) `
        -Force | Out-Null
    $cloneCreated = $false
    try {
        $cloneOutput = & $GitExecutable -c core.autocrlf=false clone --quiet `
            --no-hardlinks --no-checkout -- $repository $DestinationPath 2>&1 |
            Out-String
        if ($LASTEXITCODE -ne 0) {
            throw "Could not create the isolated agent worktree: $cloneOutput"
        }
        $cloneCreated = $true
        $checkoutOutput = & $GitExecutable -C $DestinationPath `
            -c core.autocrlf=false checkout --quiet --detach HEAD 2>&1 |
            Out-String
        if ($LASTEXITCODE -ne 0) {
            throw "Could not prepare the isolated agent worktree: $checkoutOutput"
        }

        $changed = @(
            & $GitExecutable -C $repository -c core.quotepath=false `
                diff --name-only HEAD
        )
        if ($LASTEXITCODE -ne 0) {
            throw "Could not inspect tracked audit worktree changes."
        }
        $untracked = @(
            & $GitExecutable -C $repository -c core.quotepath=false `
                ls-files --others --exclude-standard
        )
        if ($LASTEXITCODE -ne 0) {
            throw "Could not inspect untracked audit worktree files."
        }
        foreach ($file in @($changed + $untracked | Sort-Object -Unique)) {
            $normalized = ([string]$file).Replace("\", "/")
            if ($normalized -notmatch '^[A-Za-z0-9_./-]+$' -or
                $normalized -match '(^|/)\.\.(/|$)') {
                throw "Unsupported path in audit worktree: $normalized"
            }
            $source = Join-Path $repository ($normalized.Replace("/", "\"))
            $destination = Join-Path $DestinationPath `
                ($normalized.Replace("/", "\"))
            if (-not (Test-Path -LiteralPath $source)) {
                Remove-Item -LiteralPath $destination -Force `
                    -ErrorAction SilentlyContinue
                continue
            }
            $item = Get-Item -LiteralPath $source -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Audit worktree changes contain a symlink: $normalized"
            }
            if ($item.PSIsContainer) {
                New-Item -ItemType Directory -Path $destination -Force | Out-Null
                continue
            }
            New-Item -ItemType Directory -Path (Split-Path $destination -Parent) `
                -Force | Out-Null
            Copy-Item -LiteralPath $source -Destination $destination -Force
        }

        $localConfig = Join-Path $repository "config.yaml"
        if (Test-Path -LiteralPath $localConfig -PathType Leaf) {
            Copy-Item -LiteralPath $localConfig `
                -Destination (Join-Path $DestinationPath "config.yaml") -Force
        }
        return $DestinationPath
    }
    catch {
        if ($cloneCreated -and (Test-Path -LiteralPath $DestinationPath)) {
            Remove-Item -LiteralPath $DestinationPath -Recurse -Force
        }
        throw
    }
}

function Remove-PixstarAgentWorktree {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$ScratchPath
    )

    if (-not (Test-Path -LiteralPath $Path)) {
        return
    }
    $resolvedPath = (Resolve-Path -LiteralPath $Path).Path
    $resolvedScratch = (Resolve-Path -LiteralPath $ScratchPath).Path
    $prefix = $resolvedScratch.TrimEnd("\") + "\"
    if (-not $resolvedPath.StartsWith(
            $prefix,
            [StringComparison]::OrdinalIgnoreCase
        )) {
        throw "Refusing to remove an agent worktree outside the run directory: $Path"
    }
    $item = Get-Item -LiteralPath $resolvedPath -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Refusing to remove a symlinked agent worktree: $Path"
    }
    Remove-Item -LiteralPath $resolvedPath -Recurse -Force
}

function Get-PixstarWorktreeManifest {
    [CmdletBinding()]
    param([Parameter(Mandatory = $true)][string]$WorktreePath)

    $root = (Resolve-Path -LiteralPath $WorktreePath).Path
    $manifest = @{}

    function Add-PixstarDirectoryToManifest {
        param([string]$DirectoryPath, [string]$RelativePrefix)

        foreach ($item in Get-ChildItem -LiteralPath $DirectoryPath -Force) {
            if ([string]::IsNullOrEmpty($RelativePrefix) -and
                $item.Name -eq ".git") {
                continue
            }
            $relative = if ([string]::IsNullOrEmpty($RelativePrefix)) {
                $item.Name
            }
            else {
                "$RelativePrefix/$($item.Name)"
            }
            $relative = $relative.Replace("\", "/")
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Worktree preservation cannot copy a symlink: $relative"
            }
            if ($item.PSIsContainer) {
                $manifest[$relative] = "directory"
                Add-PixstarDirectoryToManifest -DirectoryPath $item.FullName `
                    -RelativePrefix $relative
            }
            else {
                $manifest[$relative] = (Get-FileHash -LiteralPath $item.FullName `
                    -Algorithm SHA256).Hash
            }
        }
    }

    Add-PixstarDirectoryToManifest -DirectoryPath $root -RelativePrefix ""
    return $manifest
}

function Assert-PixstarWorktreeManifestsEqual {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][hashtable]$Expected,
        [Parameter(Mandatory = $true)][hashtable]$Actual
    )

    if ($Expected.Count -ne $Actual.Count) {
        throw "Preserved audit worktree has a different entry count."
    }
    foreach ($path in $Expected.Keys) {
        if (-not $Actual.ContainsKey($path) -or
            $Actual[$path] -ne $Expected[$path]) {
            throw "Preserved audit worktree differs at: $path"
        }
    }
}

function Save-PixstarAuditWorktree {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$RepositoryPath,
        [Parameter(Mandatory = $true)][string]$WorktreePath,
        [Parameter(Mandatory = $true)][string]$DestinationPath,
        [Parameter(Mandatory = $true)][string]$StatePath,
        [Parameter(Mandatory = $true)][string]$StateDestinationPath,
        [Parameter(Mandatory = $true)][string]$GitExecutable
    )

    $repository = (Resolve-Path -LiteralPath $RepositoryPath).Path
    $source = (Resolve-Path -LiteralPath $WorktreePath).Path
    $state = (Resolve-Path -LiteralPath $StatePath).Path
    if (Test-Path -LiteralPath $DestinationPath) {
        throw "Audit preservation destination already exists: $DestinationPath"
    }
    if (Test-Path -LiteralPath $StateDestinationPath) {
        throw "Audit state preservation destination already exists: $StateDestinationPath"
    }

    $topLevelOutput = & $GitExecutable -C $source rev-parse --show-toplevel 2>&1
    if ($LASTEXITCODE -ne 0 -or
        [IO.Path]::GetFullPath(([string]$topLevelOutput).Trim()) -ne
        [IO.Path]::GetFullPath($source)) {
        throw "The audit worktree path is not its Git top level: $source"
    }
    $head = (& $GitExecutable -C $source rev-parse HEAD 2>&1).Trim()
    if ($LASTEXITCODE -ne 0) {
        throw "Could not resolve the audit worktree HEAD: $head"
    }
    $statusBefore = @(
        & $GitExecutable -C $source status --porcelain `
            --untracked-files=all --ignored=matching
    )
    if ($LASTEXITCODE -ne 0) {
        throw "Could not inspect the audit worktree status."
    }
    $stagedBefore = & $GitExecutable -C $source diff --cached --binary 2>&1 |
        Out-String
    if ($LASTEXITCODE -ne 0) {
        throw "Could not inspect the audit worktree index."
    }
    $sourceManifest = Get-PixstarWorktreeManifest -WorktreePath $source
    $stateHash = (Get-FileHash -LiteralPath $state -Algorithm SHA256).Hash
    $destinationCreated = $false
    $stateCreated = $false
    $archiveVerified = $false

    try {
        New-Item -ItemType Directory -Path (
            Split-Path $DestinationPath -Parent
        ) -Force | Out-Null
        $cloneOutput = & $GitExecutable -c core.autocrlf=false clone --quiet `
            --no-hardlinks --no-checkout -- $repository $DestinationPath 2>&1 |
            Out-String
        if ($LASTEXITCODE -ne 0) {
            throw "Could not create the preserved Git snapshot: $cloneOutput"
        }
        $destinationCreated = $true
        $checkoutOutput = & $GitExecutable -C $DestinationPath `
            -c core.autocrlf=false checkout --quiet --detach $head 2>&1 |
            Out-String
        if ($LASTEXITCODE -ne 0) {
            throw "Could not check out the preserved audit HEAD: $checkoutOutput"
        }

        Get-ChildItem -LiteralPath $DestinationPath -Force |
            Where-Object { $_.Name -ne ".git" } |
            Remove-Item -Recurse -Force
        foreach ($item in Get-ChildItem -LiteralPath $source -Force) {
            if ($item.Name -eq ".git") {
                continue
            }
            Copy-Item -LiteralPath $item.FullName `
                -Destination (Join-Path $DestinationPath $item.Name) `
                -Recurse -Force
        }

        $sourceIndexRaw = (& $GitExecutable -C $source `
            rev-parse --git-path index).Trim()
        $destinationIndexRaw = (& $GitExecutable -C $DestinationPath `
            rev-parse --git-path index).Trim()
        $sourceIndex = if ([IO.Path]::IsPathRooted($sourceIndexRaw)) {
            $sourceIndexRaw
        }
        else {
            Join-Path $source $sourceIndexRaw
        }
        $destinationIndex = if ([IO.Path]::IsPathRooted($destinationIndexRaw)) {
            $destinationIndexRaw
        }
        else {
            Join-Path $DestinationPath $destinationIndexRaw
        }
        if ($LASTEXITCODE -ne 0 -or
            -not (Test-Path -LiteralPath $sourceIndex -PathType Leaf) -or
            -not (Test-Path -LiteralPath (
                Split-Path $destinationIndex -Parent
            ) -PathType Container)) {
            throw "Could not locate the source or destination Git index."
        }
        Copy-Item -LiteralPath $sourceIndex `
            -Destination $destinationIndex -Force

        Copy-Item -LiteralPath $state -Destination $StateDestinationPath
        $stateCreated = $true
        $preservedStateHash = (Get-FileHash `
            -LiteralPath $StateDestinationPath -Algorithm SHA256).Hash
        if ($preservedStateHash -ne $stateHash) {
            throw "Preserved audit state hash did not match the source."
        }

        $destinationHead = (
            & $GitExecutable -C $DestinationPath rev-parse HEAD
        ).Trim()
        if ($LASTEXITCODE -ne 0 -or $destinationHead -ne $head) {
            throw "Preserved audit worktree HEAD did not match the source."
        }
        $statusAfter = @(
            & $GitExecutable -C $DestinationPath status --porcelain `
                --untracked-files=all --ignored=matching
        )
        if ($LASTEXITCODE -ne 0 -or
            ($statusAfter -join "`n") -ne ($statusBefore -join "`n")) {
            throw "Preserved audit worktree status did not match the source. " +
                "Expected: [$($statusBefore -join ' | ')]; actual: " +
                "[$($statusAfter -join ' | ')]"
        }
        $stagedAfter = & $GitExecutable -C $DestinationPath `
            diff --cached --binary 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0 -or $stagedAfter -ne $stagedBefore) {
            throw "Preserved audit worktree index did not match the source."
        }
        $destinationManifest = Get-PixstarWorktreeManifest `
            -WorktreePath $DestinationPath
        Assert-PixstarWorktreeManifestsEqual `
            -Expected $sourceManifest -Actual $destinationManifest
        $archiveVerified = $true

        $removeOutput = $null
        for ($attempt = 1; $attempt -le 3; $attempt++) {
            $removeOutput = & $GitExecutable -C $repository worktree remove `
                --force --force -- $source 2>&1 | Out-String
            if ($LASTEXITCODE -eq 0) {
                break
            }
            Start-Sleep -Milliseconds 500
        }
        if ($LASTEXITCODE -ne 0) {
            throw "Could not deregister the verified source worktree. It remains intact and the verified preservation is at ${DestinationPath}: $removeOutput"
        }
        & $GitExecutable -C $repository worktree prune
        if ($LASTEXITCODE -ne 0) {
            throw "Could not prune stale worktree metadata."
        }
        return [pscustomobject]@{
            WorktreePath = $DestinationPath
            StatePath = $StateDestinationPath
            Head = $head
        }
    }
    catch {
        if (-not $archiveVerified) {
            Remove-Item -LiteralPath $DestinationPath -Recurse -Force `
                -ErrorAction SilentlyContinue
            if ($stateCreated) {
                Remove-Item -LiteralPath $StateDestinationPath -Force `
                    -ErrorAction SilentlyContinue
            }
        }
        throw
    }
}

function Invoke-PixstarIsolatedPreCommit {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$RepositoryPath,
        [Parameter(Mandatory = $true)][string]$ScratchPath,
        [Parameter(Mandatory = $true)][string]$PythonExecutable,
        [Parameter(Mandatory = $true)][string]$GitExecutable
    )

    $repository = (Resolve-Path -LiteralPath $RepositoryPath).Path
    $scratch = (Resolve-Path -LiteralPath $ScratchPath).Path
    $checkout = Join-Path $scratch "checkout"
    if (Test-Path -LiteralPath $checkout) {
        throw "The quality checkout already exists; refusing to replace it."
    }
    $cloneCreated = $false
    try {
        $cloneOutput = & $GitExecutable -c core.autocrlf=false clone --quiet `
            --no-hardlinks --no-checkout -- $repository $checkout 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0) {
            throw "Could not create the isolated quality checkout: $cloneOutput"
        }
        $cloneCreated = $true
        $checkoutOutput = & $GitExecutable -C $checkout -c core.autocrlf=false `
            checkout --quiet --detach HEAD 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0) {
            throw "Could not prepare the isolated quality checkout: $checkoutOutput"
        }
        $changed = @(& $GitExecutable -C $repository -c core.quotepath=false `
            diff --name-only HEAD)
        if ($LASTEXITCODE -ne 0) {
            throw "Could not inspect tracked changes for pre-commit."
        }
        $untracked = @(& $GitExecutable -C $repository -c core.quotepath=false `
            ls-files --others --exclude-standard)
        if ($LASTEXITCODE -ne 0) {
            throw "Could not inspect untracked files for pre-commit."
        }
        foreach ($file in @($changed + $untracked | Sort-Object -Unique)) {
            if ($file -notmatch '^[A-Za-z0-9_./-]+$' -or
                $file -match '(^|/)\.\.(/|$)') {
                throw "Unsupported path in audit changes: $file"
            }
            $source = Join-Path $repository $file
            $item = Get-Item -LiteralPath $source -Force -ErrorAction Stop
            if (-not $item.PSIsContainer -and
                ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw "Audit changes contain a symlink: $file"
            }
            $destination = Join-Path $checkout $file
            if ($item.PSIsContainer) {
                New-Item -ItemType Directory -Path $destination -Force | Out-Null
                continue
            }
            New-Item -ItemType Directory -Path (Split-Path $destination -Parent) `
                -Force | Out-Null
            Copy-Item -LiteralPath $source -Destination $destination -Force
        }
        & $GitExecutable -C $checkout add --all *> $null
        if ($LASTEXITCODE -ne 0) {
            throw "Could not stage files in the isolated quality checkout."
        }
        Push-Location $checkout
        try {
            $output = & $PythonExecutable -m pre_commit run --all-files 2>&1 |
                Out-String
            $exitCode = $LASTEXITCODE
        }
        finally {
            Pop-Location
        }
        return [pscustomobject]@{ ExitCode = $exitCode; Output = $output }
    }
    finally {
        if ($cloneCreated -and (Test-Path -LiteralPath $checkout)) {
            $resolved = (Resolve-Path -LiteralPath $checkout).Path
            Remove-Item -LiteralPath $resolved -Recurse -Force
        }
    }
}

function Get-PixstarRuntimePayloadDigest {
    [CmdletBinding()]
    param([Parameter(Mandatory = $true)][string]$RepositoryPath)

    $repository = (Resolve-Path $RepositoryPath).Path
    $relativeFiles = @(
        "config.yaml",
        "pyproject.toml",
        "deploy\pixstar-uploader.service"
    )
    $relativeFiles += Get-ChildItem `
        -Path (Join-Path $repository "src\pixstar_uploader") `
        -Filter "*.py" -File -Recurse |
        ForEach-Object {
            [IO.Path]::GetRelativePath($repository, $_.FullName).
                Replace("\", "/")
        }
    $entries = foreach ($relative in $relativeFiles | Sort-Object -Unique) {
        $file = Join-Path $repository $relative
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
            throw "Runtime payload file is missing: $relative"
        }
        "$relative $((Get-FileHash $file -Algorithm SHA256).Hash)"
    }
    $bytes = [Text.Encoding]::UTF8.GetBytes($entries -join "`n")
    $hasher = [Security.Cryptography.SHA256]::Create()
    try {
        return [Convert]::ToHexString($hasher.ComputeHash($bytes)).
            ToLowerInvariant()
    }
    finally {
        $hasher.Dispose()
    }
}

function Get-PixstarCopilotArguments {
    [CmdletBinding()]
    param()

    return @(
        "--allow-all-tools",
        "--available-tools=view,glob,grep,edit,create,apply_patch,skill",
        "--deny-tool=shell",
        "--disable-builtin-mcps",
        "--no-ask-user",
        "--no-auto-update"
    )
}

function Invoke-PixstarPromptProcess {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$ExecutablePath,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$Prompt,
        [ValidateRange(1, 7200)][int]$TimeoutSeconds = 1800
    )

    $startInfo = [Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = $ExecutablePath
    $startInfo.WorkingDirectory = $WorkingDirectory
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardInput = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $Arguments | ForEach-Object { $startInfo.ArgumentList.Add($_) }
    $process = [Diagnostics.Process]::new()
    $process.StartInfo = $startInfo
    try {
        if (-not $process.Start()) {
            throw "Could not start process '$ExecutablePath'."
        }
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        $process.StandardInput.WriteLine($Prompt)
        $process.StandardInput.Close()
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            $process.Kill()
            $process.WaitForExit()
            throw "Process '$ExecutablePath' timed out after $TimeoutSeconds seconds."
        }
        $process.WaitForExit()
        return [pscustomobject]@{
            ExitCode = $process.ExitCode
            Output = $stdout.GetAwaiter().GetResult() +
                $stderr.GetAwaiter().GetResult()
        }
    }
    finally {
        $process.Dispose()
    }
}

Export-ModuleMember -Function Assert-PixstarAuditTestConsistency,
    Invoke-PixstarValidatedRepair,
    Get-PixstarRepositoryManifest,
    Assert-PixstarAuditAgentChanges,
    Save-PixstarAuditWorktree,
    New-PixstarAgentWorktree,
    Remove-PixstarAgentWorktree,
    Invoke-PixstarIsolatedPreCommit,
    Get-PixstarRuntimePayloadDigest,
    Get-PixstarCopilotArguments,
    Invoke-PixstarPromptProcess
