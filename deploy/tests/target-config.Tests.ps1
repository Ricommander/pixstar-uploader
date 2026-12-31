$modulePath = Join-Path $PSScriptRoot "..\pixstar-target.psm1"

Describe "Central Pix-Star target configuration" {
    BeforeAll {
        Import-Module $modulePath -Force
    }

    It "reads the server and log directory from one configuration" {
        $path = Join-Path $TestDrive "target.json"
        '{"Server":"example-host","RemoteLogDirectory":"/var/log/pixstar"}' |
            Set-Content -Path $path -Encoding UTF8

        $target = Get-PixstarTarget -Path $path

        $target.Server | Should Be "example-host"
        $target.RemoteLogDirectory | Should Be "/var/log/pixstar"
    }

    It "rejects an invalid SSH server" {
        $path = Join-Path $TestDrive "invalid.json"
        '{"Server":"","RemoteLogDirectory":"/var/log/pixstar"}' |
            Set-Content -Path $path -Encoding UTF8

        $message = $null
        try { Get-PixstarTarget -Path $path } catch { $message = $_.Exception.Message }

        $message | Should Match "SSH server"
    }

    It "rejects a relative or empty log directory" {
        $path = Join-Path $TestDrive "invalid-log.json"
        '{"Server":"example-host","RemoteLogDirectory":"logs"}' |
            Set-Content -Path $path -Encoding UTF8

        $message = $null
        try { Get-PixstarTarget -Path $path } catch { $message = $_.Exception.Message }

        $message | Should Match "absolute Linux log directory"
    }

    It "accepts and validates an optional legacy state directory" {
        $path = Join-Path $TestDrive "legacy.json"
        @'
{
  "Server": "example-host",
  "RemoteLogDirectory": "/opt/pixstar-uploader/.pixstar/logs",
  "LegacyStateDirectory": "/media/storage_media/other/pixstar-state"
}
'@ | Set-Content -Path $path -Encoding UTF8

        $target = Get-PixstarTarget -Path $path

        $target.LegacyStateDirectory |
            Should Be "/media/storage_media/other/pixstar-state"
    }

    It "rejects an invalid optional legacy state directory" {
        $path = Join-Path $TestDrive "legacy-invalid.json"
        @'
{"Server":"example-host","RemoteLogDirectory":"/var/log/pixstar","LegacyStateDirectory":"relative/state"}
'@ | Set-Content -Path $path -Encoding UTF8

        $message = $null
        try { Get-PixstarTarget -Path $path } catch {
            $message = $_.Exception.Message
        }

        $message | Should Match "legacy state directory"
    }

    It "uses the configured server for deployment preflight" {
        $path = Join-Path $TestDrive "deploy-target.json"
        '{"Server":"example-host","RemoteLogDirectory":"/var/log/pixstar"}' |
            Set-Content -Path $path -Encoding UTF8
        $global:PixstarTestSshArguments = @()
        Mock ssh.exe {
            $global:PixstarTestSshArguments = @($args)
            $global:LASTEXITCODE = 0
        }

        & (Join-Path $PSScriptRoot "..\update-server.ps1") `
            -TargetConfigPath $path -CheckOnly

        ($global:PixstarTestSshArguments -contains "example-host") | Should Be $true
        Remove-Variable -Name PixstarTestSshArguments -Scope Global
    }

    It "keeps the local target configuration out of Git" {
        $repository = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
        & git.exe -C $repository check-ignore --quiet --no-index "deploy/target.json"
        $LASTEXITCODE | Should Be 0
    }
}
