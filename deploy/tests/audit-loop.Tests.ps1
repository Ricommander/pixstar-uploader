$modulePath = Join-Path $PSScriptRoot "..\pixstar-audit-loop.psm1"
Import-Module $modulePath -Force

Describe "Pix-Star audit repair contract" {
    It "stops on a requirement/test conflict" {
        $message = $null
        try {
            Assert-PixstarAuditTestConsistency `
                -AgentOutput "REQUIREMENT_TEST_CONFLICT: tests/test_example.py"
        }
        catch { $message = $_.Exception.Message }

        $message | Should Match "requirement"
        $message | Should Match "audit-agent.log"
    }

    It "does not repair without a confirmed finding" {
        $result = Invoke-PixstarValidatedRepair `
            -PrepareTests { [pscustomobject]@{ Tests = @() } } `
            -RunRedTests { throw "unexpected test" } `
            -Repair { throw "unexpected repair" } `
            -RunQualityGates { throw "unexpected quality" }

        $result.Repaired | Should Be $false
    }

    It "requires a red test before repair and quality gates afterward" {
        $state = [pscustomobject]@{ Steps = @() }
        $result = Invoke-PixstarValidatedRepair `
            -PrepareTests {
                $state.Steps += "prepare"
                [pscustomobject]@{ Tests = @("tests/test_new.py") }
            } `
            -RunRedTests {
                param($tests)
                $state.Steps += "red"
                [pscustomobject]@{
                    ExitCode = 1
                    Output = "FAILED tests/test_new.py"
                }
            } `
            -Repair {
                $state.Steps += "repair"
                [pscustomobject]@{ ExitCode = 0 }
            } `
            -RunQualityGates {
                $state.Steps += "quality"
                [pscustomobject]@{ ExitCode = 0 }
            }

        ($state.Steps -join ",") | Should Be "prepare,red,repair,quality"
        $result.Repaired | Should Be $true
    }

    It "rejects tests that do not fail first" {
        $message = $null
        try {
            Invoke-PixstarValidatedRepair `
                -PrepareTests { [pscustomobject]@{ Tests = @("tests/test_new.py") } } `
                -RunRedTests { [pscustomobject]@{ ExitCode = 0; Output = "passed" } } `
                -Repair { throw "unexpected repair" } `
                -RunQualityGates { throw "unexpected quality" }
        }
        catch { $message = $_.Exception.Message }

        $message | Should Match "fail before implementation"
    }

    It "is used by the audit runner" {
        $runner = Get-Content `
            (Join-Path $PSScriptRoot "..\run-daily-audit.ps1") -Raw
        $tokens = $null
        $errors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseInput(
            $runner, [ref]$tokens, [ref]$errors
        )
        $commands = $ast.FindAll({
            param($node)
            $node -is [System.Management.Automation.Language.CommandAst]
        }, $true) | ForEach-Object { $_.GetCommandName() }

        (@($commands) -contains "Invoke-PixstarValidatedRepair") | Should Be $true
    }

    It "requires a new test file and an actually failing behavior" {
        $runner = Get-Content `
            (Join-Path $PSScriptRoot "..\run-daily-audit.ps1") -Raw

        $runner | Should Match "NEW, previously non-existent file"
        $runner | Should Match "must be expected to fail on the current implementation"
        $runner | Should Match "Coverage-only or already-correct behavior is not a finding"
    }

    It "tests the code from the selected isolated worktree" {
        $runner = Get-Content `
            (Join-Path $PSScriptRoot "..\run-daily-audit.ps1") -Raw

        $runner | Should Match '\$env:PYTHONPATH'
        $runner | Should Match 'Join-Path \$WorkingDirectory "src"'
    }
}

Describe "Pix-Star audit agent boundary" {
    It "denies shell, MCP, and user questions" {
        $arguments = Get-PixstarCopilotArguments
        $tools = $arguments | Where-Object { $_ -like "--available-tools=*" }

        (@($arguments) -contains "--deny-tool=shell") | Should Be $true
        (@($arguments) -contains "--disable-builtin-mcps") | Should Be $true
        (@($arguments) -contains "--no-ask-user") | Should Be $true
        $tools | Should Be "--available-tools=view,glob,grep,edit,create,apply_patch,skill"
    }

    It "streams a large prompt through stdin" {
        $pwsh = Join-Path $PSHOME "pwsh.exe"
        $prompt = "x" * 50000
        $arguments = @(
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "[Console]::Out.Write([Console]::In.ReadToEnd())"
        )

        $result = Invoke-PixstarPromptProcess `
            -ExecutablePath $pwsh `
            -WorkingDirectory $PWD.Path `
            -Arguments $arguments `
            -Prompt $prompt `
            -TimeoutSeconds 30

        $result.ExitCode | Should Be 0
        $result.Output.TrimEnd([char[]]"`r`n") | Should Be $prompt
    }
}

Describe "Pix-Star isolated audit gates" {
    It "allows only brand-new root-level test files during audit" {
        $repository = Join-Path $TestDrive (
            "audit-change-" + [guid]::NewGuid().ToString("N")
        )
        New-Item -ItemType Directory -Path (
            Join-Path $repository "tests"
        ) -Force | Out-Null
        New-Item -ItemType Directory -Path (
            Join-Path $repository "src\pixstar_uploader"
        ) -Force | Out-Null
        Set-Content (Join-Path $repository "tests\test_existing.py") `
            "def test_existing(): pass"
        Set-Content (Join-Path $repository `
            "src\pixstar_uploader\example.py") "VALUE = 1"
        Set-Content (Join-Path $repository "config.yaml") "state_dir: /state"
        & git.exe -C $repository init --quiet
        & git.exe -C $repository add .
        & git.exe -C $repository `
            -c user.name=Fixture `
            -c user.email=fixture@example.invalid `
            commit --quiet -m fixture
        $git = (Get-Command git.exe).Source
        $before = Get-PixstarRepositoryManifest `
            -RepositoryPath $repository -GitExecutable $git
        Set-Content (Join-Path $repository "tests\test_new_finding.py") `
            "def test_new_finding(): assert False"

        $newTests = Assert-PixstarAuditAgentChanges `
            -RepositoryPath $repository `
            -GitExecutable $git `
            -BeforeManifest $before

        @($newTests) | Should Be @("tests/test_new_finding.py")
    }

    It "rejects edits to an existing test before copying audit work" {
        $repository = Join-Path $TestDrive (
            "audit-protected-" + [guid]::NewGuid().ToString("N")
        )
        New-Item -ItemType Directory -Path (
            Join-Path $repository "tests"
        ) -Force | Out-Null
        Set-Content (Join-Path $repository "tests\test_uploader.py") `
            "def test_existing(): pass"
        & git.exe -C $repository init --quiet
        & git.exe -C $repository add .
        & git.exe -C $repository `
            -c user.name=Fixture `
            -c user.email=fixture@example.invalid `
            commit --quiet -m fixture
        $git = (Get-Command git.exe).Source
        $before = Get-PixstarRepositoryManifest `
            -RepositoryPath $repository -GitExecutable $git
        Add-Content (Join-Path $repository "tests\test_uploader.py") `
            "`ndef test_extra(): pass"

        $message = $null
        try {
            Assert-PixstarAuditAgentChanges `
                -RepositoryPath $repository `
                -GitExecutable $git `
                -BeforeManifest $before
        }
        catch { $message = $_.Exception.Message }

        $message | Should Match "protected path"
        $message | Should Match "tests/test_uploader.py"
    }

    It "copies prior repair state into the disposable audit snapshot" {
        $repository = Join-Path $TestDrive (
            "audit-snapshot-" + [guid]::NewGuid().ToString("N")
        )
        $destination = Join-Path $TestDrive (
            "audit-copy-" + [guid]::NewGuid().ToString("N")
        )
        New-Item -ItemType Directory -Path (
            Join-Path $repository "src\pixstar_uploader"
        ), (Join-Path $repository "tests") -Force | Out-Null
        @'
.pixstar
config.yaml
'@ | Set-Content (Join-Path $repository ".gitignore")
        Set-Content (
            Join-Path $repository "src\pixstar_uploader\example.py"
        ) "VALUE = 1"
        Set-Content (Join-Path $repository "tests\test_existing.py") `
            "def test_existing(): pass"
        & git.exe -C $repository init --quiet
        & git.exe -C $repository add .
        & git.exe -C $repository `
            -c user.name=Fixture `
            -c user.email=fixture@example.invalid `
            commit --quiet -m fixture
        Set-Content (
            Join-Path $repository "src\pixstar_uploader\example.py"
        ) "VALUE = 2"
        Set-Content (Join-Path $repository "tests\test_approved_new.py") `
            "def test_approved_new(): pass"
        Set-Content (Join-Path $repository "config.yaml") `
            "state_dir: /private/state"
        $git = (Get-Command git.exe).Source

        New-PixstarAgentWorktree `
            -RepositoryPath $repository `
            -DestinationPath $destination `
            -GitExecutable $git | Out-Null

        (Get-Content (
            Join-Path $destination "src\pixstar_uploader\example.py"
        ) -Raw).Trim() | Should Be "VALUE = 2"
        (Get-Content (
            Join-Path $destination "tests\test_approved_new.py"
        ) -Raw).Trim() | Should Be "def test_approved_new(): pass"
        (Get-Content (Join-Path $destination "config.yaml") -Raw).Trim() |
            Should Be "state_dir: /private/state"
        Set-Content (
            Join-Path $destination "src\pixstar_uploader\example.py"
        ) "VALUE = 3"
        (Get-Content (
            Join-Path $repository "src\pixstar_uploader\example.py"
        ) -Raw).Trim() | Should Be "VALUE = 2"
    }

    It "does not let hooks mutate the audit worktree" {
        $repository = Join-Path $TestDrive (
            "quality-repo-" + [guid]::NewGuid().ToString("N")
        )
        $check = Join-Path $TestDrive (
            "quality-check-" + [guid]::NewGuid().ToString("N")
        )
        New-Item -ItemType Directory -Path $repository, $check -Force |
            Out-Null
        @'
repos:
  - repo: local
    hooks:
      - id: mutate
        name: mutate
        entry: pwsh -NoProfile -File mutate.ps1
        language: system
        pass_filenames: false
        always_run: true
'@ | Set-Content (Join-Path $repository ".pre-commit-config.yaml")
        @'
if (-not (Test-Path "tests/test_new.py")) { exit 1 }
Set-Content "untouched.txt" "changed"
'@ | Set-Content (Join-Path $repository "mutate.ps1")
        Set-Content (Join-Path $repository "untouched.txt") "original"
        & git.exe -C $repository init --quiet
        & git.exe -C $repository add .
        & git.exe -C $repository `
            -c user.name=Fixture `
            -c user.email=fixture@example.invalid `
            commit --quiet -m "Create fixture"
        if ($LASTEXITCODE -ne 0) {
            throw "Could not create quality fixture."
        }
        New-Item -ItemType Directory `
            -Path (Join-Path $repository "tests") | Out-Null
        Set-Content (Join-Path $repository "tests\test_new.py") `
            "def test_new(): pass"
        $python = (Resolve-Path (Join-Path $PSScriptRoot `
            "..\..\.venv\Scripts\python.exe")).Path
        $git = (Get-Command git.exe).Source

        $result = Invoke-PixstarIsolatedPreCommit `
            -RepositoryPath $repository `
            -ScratchPath $check `
            -PythonExecutable $python `
            -GitExecutable $git

        $result.ExitCode | Should Be 1
        (Get-Content (Join-Path $repository "untouched.txt") -Raw).Trim() |
            Should Be "original"
        (Test-Path (Join-Path $check "checkout")) | Should Be $false
    }

    It "detects runtime changes but ignores documentation" {
        $root = Join-Path $TestDrive (
            "digest-" + [guid]::NewGuid().ToString("N")
        )
        $package = Join-Path $root "src\pixstar_uploader"
        $deploy = Join-Path $root "deploy"
        New-Item -ItemType Directory -Path $package, $deploy -Force | Out-Null
        Set-Content (Join-Path $root "pyproject.toml") "[build-system]"
        Set-Content (Join-Path $root "config.yaml") "state_dir: /var/state"
        Set-Content (Join-Path $deploy "pixstar-uploader.service") "[Service]"
        Set-Content (Join-Path $package "__init__.py") '__version__ = "1"'

        $initial = Get-PixstarRuntimePayloadDigest -RepositoryPath $root
        Set-Content (Join-Path $root "README.md") "docs only"
        $documentationOnly = Get-PixstarRuntimePayloadDigest `
            -RepositoryPath $root
        Set-Content (Join-Path $package "__init__.py") '__version__ = "2"'
        $runtimeChanged = Get-PixstarRuntimePayloadDigest `
            -RepositoryPath $root

        $documentationOnly | Should Be $initial
        ($runtimeChanged -ne $initial) | Should Be $true
    }
}
