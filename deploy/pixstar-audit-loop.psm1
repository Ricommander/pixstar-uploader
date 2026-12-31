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
    Invoke-PixstarIsolatedPreCommit,
    Get-PixstarRuntimePayloadDigest,
    Get-PixstarCopilotArguments,
    Invoke-PixstarPromptProcess
