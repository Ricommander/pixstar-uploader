Describe "Runtime deployment packaging" {
    It "excludes generated metadata from the workspace source tree" {
        $repository = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
        $fixture = Join-Path $TestDrive (
            "packaging-" + [guid]::NewGuid().ToString("N")
        )
        New-Item -ItemType Directory -Path (Join-Path $fixture "src"),
            (Join-Path $fixture "deploy") -Force | Out-Null
        Copy-Item (Join-Path $repository "config.example.yaml") `
            (Join-Path $fixture "config.yaml")
        Copy-Item (Join-Path $repository "pyproject.toml") $fixture
        Copy-Item (Join-Path $repository "README.md") $fixture
        Copy-Item (Join-Path $repository "src\pixstar_uploader") `
            (Join-Path $fixture "src") -Recurse
        foreach ($name in @(
                "__init__.py",
                "deploy_archive.py",
                "render_service.py",
                "pixstar-uploader.service"
            )) {
            Copy-Item (Join-Path $repository "deploy\$name") `
                (Join-Path $fixture "deploy")
        }
        $eggInfo = Join-Path $fixture "src\pixstar_uploader.egg-info"
        New-Item -ItemType Directory -Path $eggInfo -Force | Out-Null
        "generated" | Set-Content (Join-Path $eggInfo "SOURCES.txt")
        $python = (Resolve-Path (Join-Path $repository `
            ".venv\Scripts\python.exe")).Path
        Mock ssh.exe { $global:LASTEXITCODE = 0 }
        Mock scp.exe { $global:LASTEXITCODE = 0 }

        {
            & (Join-Path $repository "deploy\update-server.ps1") `
                -Server "fixture-host" `
                -RepositoryPath $fixture `
                -PythonExecutable $python
        } | Should Not Throw
    }
}
