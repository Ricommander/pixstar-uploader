Describe "Installation configuration preflight" {
    It "validates the local configuration before operator confirmation" {
        $installer = Get-Content -Raw `
            (Join-Path $PSScriptRoot "..\install-server.ps1")
        $validation = $installer.IndexOf("--validate-only")
        $confirmation = $installer.IndexOf("Read-Host")

        $validation | Should BeGreaterThan -1
        $confirmation | Should BeGreaterThan -1
        ($validation -lt $confirmation) | Should Be $true
    }

    It "passes the configured legacy state source to the isolated installer" {
        $installer = Get-Content -Raw `
            (Join-Path $PSScriptRoot "..\install-server.ps1")

        $installer | Should Match "LegacyStateDirectory"
        $installer | Should Match "PIXSTAR_LEGACY_STATE_DIR"
        $installer | Should Match "migrate_state.py"
    }

    It "supports Ubuntu 26.04 in local and remote preflights" {
        $localInstaller = Get-Content -Raw `
            (Join-Path $PSScriptRoot "..\install-server.ps1")
        $remoteInstaller = Get-Content -Raw `
            (Join-Path $PSScriptRoot "..\install.sh")

        $localInstaller | Should Match "22\.04\|24\.04\|26\.04"
        $remoteInstaller | Should Match "22\.04\|24\.04\|26\.04"
    }
}
