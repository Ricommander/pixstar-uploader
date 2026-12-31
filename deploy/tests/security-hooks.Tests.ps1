$config = (Resolve-Path (Join-Path $PSScriptRoot `
    "..\..\.pre-commit-config.yaml")).Path
$preCommit = (Resolve-Path (Join-Path $PSScriptRoot `
    "..\..\.venv\Scripts\pre-commit.exe")).Path

Describe "Secret detection hook" {
    It "accepts ordinary files and rejects private-key markers" {
        $repository = Join-Path $TestDrive "security-repo"
        New-Item -ItemType Directory -Path $repository -Force | Out-Null
        Copy-Item $config (Join-Path $repository ".pre-commit-config.yaml")
        & git.exe -C $repository init --quiet
        $sample = Join-Path $repository "sample.txt"
        Set-Content $sample "ordinary test text"
        Push-Location $repository
        try {
            $ordinary = & $preCommit run detect-private-key `
                --files sample.txt 2>&1 | Out-String
            $ordinaryExit = $LASTEXITCODE
            Set-Content $sample ("-----BEGIN " + "PRIVATE KEY-----")
            $secret = & $preCommit run detect-private-key `
                --files sample.txt 2>&1 | Out-String
            $secretExit = $LASTEXITCODE
        }
        finally {
            Pop-Location
        }
        if ($ordinaryExit -ne 0) {
            throw $ordinary
        }
        $secretExit | Should Not Be 0
        $secret | Should Match "Private key"
    }
}
