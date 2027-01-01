$modulePath = Join-Path $PSScriptRoot "..\pixstar-audit-loop.psm1"
Import-Module $modulePath -Force

function New-DirtyAuditFixture {
    param([string]$Root)

    $repository = Join-Path $Root "repository"
    $worktree = Join-Path $Root "automation\worktree"
    $archive = Join-Path $Root "automation\preserved-worktree-test"
    New-Item -ItemType Directory -Path (
        Join-Path $repository "tests"
    ), (Split-Path $worktree -Parent) -Force | Out-Null
    "ignored.dat" | Set-Content (Join-Path $repository ".gitignore")
    "original" | Set-Content (Join-Path $repository "tracked.txt")
    "def test_example(): pass" |
        Set-Content (Join-Path $repository "tests\test_example.py")
    & git.exe -C $repository init --quiet
    & git.exe -C $repository add .
    & git.exe -C $repository `
        -c user.name=Fixture `
        -c user.email=fixture@example.invalid `
        commit --quiet -m fixture
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create fixture repository."
    }
    $head = (& git.exe -C $repository rev-parse HEAD).Trim()
    & git.exe -C $repository worktree add --quiet --detach $worktree $head
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create fixture worktree."
    }

    "staged" | Set-Content (Join-Path $worktree "tracked.txt")
    & git.exe -C $worktree add tracked.txt
    Add-Content (Join-Path $worktree "tracked.txt") "`nunstaged"
    "untracked" | Set-Content (Join-Path $worktree "new.txt")
    "ignored" | Set-Content (Join-Path $worktree "ignored.dat")

    return [pscustomobject]@{
        Repository = $repository
        Worktree = $worktree
        Archive = $archive
        State = Join-Path $Root "automation\state.json"
        StateArchive = Join-Path $Root "automation\state-preserved.json"
        Head = $head
        Status = @(
            & git.exe -C $worktree status --porcelain `
                --untracked-files=all --ignored=matching
        )
        StagedDiff = (& git.exe -C $worktree diff --cached --binary |
            Out-String)
        Hashes = @{
            Tracked = (Get-FileHash (
                Join-Path $worktree "tracked.txt"
            ) -Algorithm SHA256).Hash
            Untracked = (Get-FileHash (
                Join-Path $worktree "new.txt"
            ) -Algorithm SHA256).Hash
            Ignored = (Get-FileHash (
                Join-Path $worktree "ignored.dat"
            ) -Algorithm SHA256).Hash
        }
    }
}

Describe "Audit worktree preservation on Windows" {
    It "copies and verifies a dirty worktree without git worktree move" {
        $fixture = New-DirtyAuditFixture -Root (
            Join-Path $TestDrive (
                "dirty-" + [guid]::NewGuid().ToString("N")
            )
        )
        [pscustomobject]@{
            BaseCommit = $fixture.Head
            ApprovedTests = @{}
            LastDeployedDigest = "kept"
        } | ConvertTo-Json |
            Set-Content $fixture.State -Encoding UTF8
        $git = (Get-Command git.exe).Source

        Save-PixstarAuditWorktree `
            -RepositoryPath $fixture.Repository `
            -WorktreePath $fixture.Worktree `
            -DestinationPath $fixture.Archive `
            -StatePath $fixture.State `
            -StateDestinationPath $fixture.StateArchive `
            -GitExecutable $git

        (Test-Path -LiteralPath $fixture.Worktree) | Should Be $false
        (Test-Path -LiteralPath $fixture.Archive) | Should Be $true
        (& git.exe -C $fixture.Archive rev-parse HEAD).Trim() |
            Should Be $fixture.Head
        $status = @(
            & git.exe -C $fixture.Archive status --porcelain `
                --untracked-files=all --ignored=matching
        )
        ($status -join "`n") | Should Be ($fixture.Status -join "`n")
        (& git.exe -C $fixture.Archive diff --cached --binary | Out-String) |
            Should Be $fixture.StagedDiff
        (Get-FileHash (
            Join-Path $fixture.Archive "tracked.txt"
        ) -Algorithm SHA256).Hash | Should Be $fixture.Hashes.Tracked
        (Get-FileHash (
            Join-Path $fixture.Archive "new.txt"
        ) -Algorithm SHA256).Hash | Should Be $fixture.Hashes.Untracked
        (Get-FileHash (
            Join-Path $fixture.Archive "ignored.dat"
        ) -Algorithm SHA256).Hash | Should Be $fixture.Hashes.Ignored
        (Get-Content $fixture.StateArchive -Raw | ConvertFrom-Json).
            LastDeployedDigest | Should Be "kept"
        @(& git.exe -C $fixture.Repository worktree list --porcelain |
            Where-Object { $_ -eq "worktree $($fixture.Worktree)" }).Count |
            Should Be 0
    }

    It "does not use git worktree move for preservation" {
        $runner = Get-Content `
            (Join-Path $PSScriptRoot "..\run-daily-audit.ps1") -Raw

        $runner | Should Not Match 'worktree", "move"'
        $runner | Should Match "Save-PixstarAuditWorktree"
    }
}
