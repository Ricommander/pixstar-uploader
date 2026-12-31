$modulePath = Join-Path $PSScriptRoot "..\pixstar-log-remote.psm1"
Import-Module $modulePath -Force

Describe "Pix-Star remote log archive" {
    It "does not require sudo by default" {
        $script = New-PixstarLogArchiveScript

        $script | Should Not Match "sudo"
        $script | Should Match "find .*log_dir"
        $script | Should Match "tar -czf"
        $script | Should Match "pixstar-uploader.log"
    }

    It "supports explicit sudo-based log access" {
        $script = New-PixstarLogArchiveScript -UseSudo

        $script | Should Match "sudo -n"
        $script | Should Match "sudo -n find"
        $script | Should Match "sudo -n tar"
    }
}
