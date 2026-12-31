[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, ValueFromRemainingArguments = $true)]
    [string[]]$Paths
)

$ErrorActionPreference = "Stop"
$candidates = @()
$git = Get-Command git.exe -ErrorAction SilentlyContinue
if ($git) {
    $candidates += Join-Path (Split-Path (Split-Path $git.Source -Parent) `
        -Parent) "bin\bash.exe"
}
$bash = Get-Command bash -ErrorAction SilentlyContinue
if ($bash -and $bash.Source -notlike "*WindowsApps*") {
    $candidates += $bash.Source
}
$candidates += @("/usr/bin/bash", "/bin/bash")
$bashPath = $candidates |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
    Select-Object -First 1
if (-not $bashPath) {
    throw "Bash is required for shell syntax validation."
}

$resolved = foreach ($path in $Paths) {
    (Resolve-Path -LiteralPath $path -ErrorAction Stop).Path
}
& $bashPath -n $resolved
exit $LASTEXITCODE
