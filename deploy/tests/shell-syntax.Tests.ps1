$checker = Join-Path $PSScriptRoot "..\check-shell-syntax.ps1"
$pwsh = Join-Path $PSHOME "pwsh.exe"

Describe "Shell syntax hook" {
    It "accepts valid shell files" {
        $file = Join-Path $TestDrive "valid.sh"
        "if true; then`n  echo ok`nfi`n" |
            Set-Content -Path $file -Encoding ASCII

        & $pwsh -NoProfile -File $checker $file *> $null

        $LASTEXITCODE | Should Be 0
    }

    It "rejects invalid shell files" {
        $file = Join-Path $TestDrive "invalid.sh"
        "if true; then`n  echo broken`n" |
            Set-Content -Path $file -Encoding ASCII

        & $pwsh -NoProfile -File $checker $file *> $null

        $LASTEXITCODE | Should Not Be 0
    }
}
