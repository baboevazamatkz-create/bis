# Exercise the existing updater against an isolated installation, without starting BIS or a database.
param([Parameter(Mandatory = $true)][string]$Archive)
$ErrorActionPreference = 'Stop'
$Stage = Join-Path $env:RUNNER_TEMP ('bis-version-' + [guid]::NewGuid().ToString('N'))
$Root = Join-Path $Stage 'installation'
$Unpacked = Join-Path $Stage 'package'
New-Item -ItemType Directory $Root -Force | Out-Null
Expand-Archive -LiteralPath $Archive -DestinationPath $Unpacked
$Package = Join-Path $Unpacked 'bis-install'
& python -m venv (Join-Path $Root 'venv')
if ($LASTEXITCODE -ne 0) { throw 'Fixture venv failed.' }
$Python = Join-Path $Root 'venv\Scripts\python.exe'
Set-Content -LiteralPath (Join-Path $Root '.pilot-installation') -Value 'isolated-version-test'
Set-Content -LiteralPath (Join-Path $Root '.env') -Value 'BIS_TEST_PRESERVE=configuration'
New-Item -ItemType Directory (Join-Path $Root 'data') | Out-Null
Set-Content -LiteralPath (Join-Path $Root 'data\sentinel') -Value 'preserve-existing-data'
$EnvBefore = (Get-FileHash (Join-Path $Root '.env')).Hash
$DataBefore = (Get-FileHash (Join-Path $Root 'data\sentinel')).Hash
@('@echo off', ('set "BIS_WEB_DIR=' + $Root + '\old-web"'),
    ('"' + $Python + '" -m bis.cli local --dir "' + $Root + '" --port 8081')) |
    Set-Content -LiteralPath (Join-Path $Root 'START-BIS.cmd')
Push-Location $Unpacked
try {
    & (Join-Path $Package 'deploy\update-pilot-windows.ps1') -BisRoot $Root -PackageDirectory '.\bis-install' -NoStart
} finally { Pop-Location }
if ((Get-FileHash (Join-Path $Root '.env')).Hash -ne $EnvBefore) { throw 'Configuration changed.' }
if ((Get-FileHash (Join-Path $Root 'data\sentinel')).Hash -ne $DataBefore) { throw 'Data changed.' }
$Expected = Get-Content (Join-Path $Package 'RELEASE.json') -Raw | ConvertFrom-Json
$Runtime = & $Python -I -c 'import json; from bis.build_info import read_build; print(json.dumps(read_build()))'
if ($LASTEXITCODE -ne 0) { throw 'Installed runtime import failed.' }
$Actual = $Runtime | ConvertFrom-Json
if ($Actual.sha -ne $Expected.source_commit -or $Actual.dirty -ne $false) { throw 'Installed runtime identity differs.' }
$App = Join-Path $Root ('releases\pto_' + $Actual.sha.Substring(0, 12))
$Frontend = Get-Content (Join-Path $App 'deploy\web\build-info.json') -Raw | ConvertFrom-Json
if ($Frontend.sha -ne $Actual.sha) { throw 'Installed frontend differs.' }
if ((Get-Content (Join-Path $Root 'START-BIS.cmd') -Raw) -notmatch [regex]::Escape((Join-Path $App 'backend'))) {
    throw 'Launcher did not select the installed release.'
}
Write-Host "Packaged Windows update preserved data and configuration: $($Actual.sha)"
