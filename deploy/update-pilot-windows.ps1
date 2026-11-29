# Update the existing local pilot, including the web interface. Preserve database and AI keys.
param([string]$BisRoot = '', [switch]$ConnectOpenAI, [string]$PackageDirectory = '', [switch]$NoStart)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Repository = 'baboevazamatkz-create/bis'
$Branch = 'codex/pilot-readiness'
$GitHubHeaders = @{ 'User-Agent' = 'BIS-Pilot-Updater'; 'Accept' = 'application/vnd.github+json' }
if (-not $BisRoot) {
    $Candidates = @('C:\BIS-Pilot', 'C:\Users\Public\BIS-Pilot', 'C:\BIS-AOSR-Trial') | Where-Object {
        (Test-Path (Join-Path $_ '.pilot-installation')) -or (Test-Path (Join-Path $_ '.aosr-trial-installation'))
    }
    if (@($Candidates).Count -ne 1) { throw 'Specify the pilot folder with -BisRoot.' }
    $BisRoot = @($Candidates)[0]
}
$BisRoot = [IO.Path]::GetFullPath($BisRoot).TrimEnd('\')
$EnvFile = Join-Path $BisRoot '.env'
$InstallMarker = Join-Path $BisRoot '.pilot-installation'
$Python = Join-Path $BisRoot 'venv\Scripts\python.exe'
if (-not (Test-Path $InstallMarker) -and (Test-Path (Join-Path $BisRoot '.aosr-trial-installation'))) {
    $InstallMarker = Join-Path $BisRoot '.aosr-trial-installation'
    $Python = Join-Path $BisRoot 'python\python.exe'
}
$Launcher = Join-Path $BisRoot 'START-BIS.cmd'
foreach ($File in @($EnvFile, $Python, $Launcher, $InstallMarker)) {
    if (-not (Test-Path $File)) { throw "Incomplete pilot installation: $File" }
}
$Running = @(Get-Process bis, python, postgres -ErrorAction SilentlyContinue | Where-Object {
    $_.Path -and $_.Path.StartsWith($BisRoot + '\', [StringComparison]::OrdinalIgnoreCase)
})
if ($Running.Count) { throw 'Close the BIS-Pilot window and wait a few seconds for its local database to stop. No data were changed.' }
$LauncherText = [IO.File]::ReadAllText($Launcher)
$WebPattern = '(?im)^set "BIS_WEB_DIR=[^"\r\n]*"'
$RunPattern = '(?im)^"[^"\r\n]+\\(?:bis|python)\.exe"(?: -I)?(?: (?:"[^"\r\n]+\\start_release\.py"|-m bis\.cli))?( local --dir .+)$'
if (-not [regex]::IsMatch($LauncherText, $WebPattern) -or [regex]::Matches($LauncherText, $RunPattern).Count -ne 1) {
    throw 'The pilot launcher has an unsupported format. No data were changed.'
}
$TempDir = Join-Path ([IO.Path]::GetTempPath()) ('bis-update-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $TempDir | Out-Null
$Archive = Join-Path $TempDir 'source.zip'
if ($PackageDirectory) {
    $Source = (Resolve-Path -LiteralPath $PackageDirectory).ProviderPath
    $Metadata = Get-Content -LiteralPath (Join-Path $Source 'RELEASE.json') -Raw | ConvertFrom-Json
    $SourceCommit = $Metadata.source_commit
    if ($SourceCommit -notmatch '^[a-f0-9]{40}$') { throw 'Invalid packaged commit.' }
    foreach ($Name in @('backend\bis\_build.json', 'deploy\web\build-info.json')) {
        $Identity = Get-Content -LiteralPath (Join-Path $Source $Name) -Raw | ConvertFrom-Json
        if ($Identity.sha -ne $SourceCommit -or $Identity.dirty -ne $false) { throw "Incorrect package identity: $Name" }
    }
    foreach ($Line in [IO.File]::ReadAllLines((Join-Path $Source 'SHA256SUMS.txt'))) {
        if ($Line -notmatch '^([a-f0-9]{64})  (.+)$') { throw 'Invalid checksum manifest.' }
        $Expected, $Relative = $Matches[1], $Matches[2]
        if ($Relative -match '(^|[\\/])\.\.([\\/]|$)|^[/\\]|:') { throw 'Invalid packaged path.' }
        if ((Get-FileHash -LiteralPath (Join-Path $Source $Relative) -Algorithm SHA256).Hash -ne $Expected) {
            throw "Damaged package: $Relative"
        }
    }
    Write-Host "1/3 Using packaged commit $SourceCommit..." -ForegroundColor Cyan
} else {
    Write-Host '1/3 Resolving the latest GitHub branch commit...' -ForegroundColor Cyan
    $Latest = Invoke-RestMethod "https://api.github.com/repos/$Repository/commits/$Branch" -Headers $GitHubHeaders
    $SourceCommit = $Latest.sha
    if ($SourceCommit -notmatch '^[a-f0-9]{40}$') { throw 'GitHub returned an invalid commit id. Update stopped.' }
    Invoke-WebRequest "https://github.com/$Repository/archive/$SourceCommit.zip" -OutFile $Archive -UseBasicParsing
    Expand-Archive $Archive (Join-Path $TempDir 'source')
    $Directories = @(Get-ChildItem (Join-Path $TempDir 'source') -Directory)
    if ($Directories.Count -ne 1) { throw 'Unexpected source archive structure.' }
    $Source = $Directories[0].FullName
    if ($Source -notmatch [regex]::Escape($SourceCommit)) { throw 'Downloaded archive does not match the resolved commit.' }
    $FrontendIdentityPath = Join-Path $Source 'deploy\web\build-info.json'
    if (-not (Test-Path -LiteralPath $FrontendIdentityPath)) {
        throw 'The online source has no versioned frontend. Download the BIS Windows ZIP and update with -PackageDirectory. No installation data were changed.'
    }
    $FrontendIdentity = Get-Content -LiteralPath $FrontendIdentityPath -Raw | ConvertFrom-Json
    if ($FrontendIdentity.sha -ne $SourceCommit -or $FrontendIdentity.dirty -ne $false) {
        throw 'The online frontend does not match this commit. Use the BIS Windows ZIP with -PackageDirectory. No installation data were changed.'
    }
}
foreach ($File in @('backend\pyproject.toml', 'deploy\web\index.html')) {
    if (-not (Test-Path (Join-Path $Source $File))) { throw "Incomplete source archive: $File" }
}
$App = Join-Path $BisRoot ('releases\pto_' + $SourceCommit.Substring(0, 12))
New-Item -ItemType Directory $App -Force | Out-Null
foreach ($Name in @('backend', 'deploy', 'docs', 'README.md')) { Copy-Item (Join-Path $Source $Name) $App -Recurse -Force }
if (-not $PackageDirectory) {
    # A source archive is compiled locally. Its frontend keeps its own build identity.
    $BuildIdentity = @{ sha = $SourceCommit; built_at = [DateTime]::UtcNow.ToString('o');
        release = ('pto_' + $SourceCommit.Substring(0, 12)); dirty = $false } | ConvertTo-Json
    [IO.File]::WriteAllText((Join-Path $App 'backend\bis\_build.json'), $BuildIdentity, (New-Object Text.UTF8Encoding $false))
}
Write-Host '2/3 Updating the application and required dependencies...'
& $Python -m pip install --upgrade (Join-Path $App 'backend')
if ($LASTEXITCODE -ne 0) { throw 'Package update failed. Keep the error above. Settings and database were preserved.' }
if ($ConnectOpenAI) {
    Write-Host 'Connect OpenAI locally. Paste the OpenAI API key below; input is hidden.' -ForegroundColor Cyan
    $SecureKey = Read-Host 'OpenAI API key (Enter keeps the saved OpenAI key)' -AsSecureString
    $KeyPointer = [IntPtr]::Zero
    $KeyText = ''
    try {
        $KeyPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecureKey)
        $KeyText = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($KeyPointer)
        $KeyText | & $Python (Join-Path $App 'deploy\set-openai.py') $BisRoot
        if ($LASTEXITCODE -ne 0) { throw 'OpenAI settings were not confirmed. Keep the error above. No model request was made.' }
    } finally {
        $KeyText = $null
        if ($KeyPointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($KeyPointer) }
        $SecureKey.Dispose()
    }
}
$Web = Join-Path $App 'deploy\web'
$LauncherText = [regex]::Replace($LauncherText, $WebPattern, [Text.RegularExpressions.MatchEvaluator]{
    param($Match)
    return 'set "BIS_WEB_DIR=' + $Web + '"'
})
$LauncherText = [regex]::Replace($LauncherText, '(?im)^set "PYTHONPATH=[^"\r\n]*"\r?\n', '')
$LauncherText = [regex]::Replace($LauncherText, $RunPattern, [Text.RegularExpressions.MatchEvaluator]{
    param($Match)
    return 'set "PYTHONPATH=' + (Join-Path $App 'backend') + '"' + [Environment]::NewLine +
        '"' + $Python + '" -m bis.cli' + $Match.Groups[1].Value
})
Copy-Item -LiteralPath $Launcher -Destination (Join-Path $App 'START-BIS.previous.cmd') -Force
[IO.File]::WriteAllText($Launcher, $LauncherText, [Text.Encoding]::Default)
$Encoding = New-Object Text.UTF8Encoding $false
if ($PackageDirectory) {
    $Manifest = $Metadata | ConvertTo-Json -Depth 5
} else {
    $Manifest = @{ release_id = ('pto_' + $SourceCommit.Substring(0, 12)); source_commit = $SourceCommit; frontend_prebuilt = $true } | ConvertTo-Json
}
[IO.File]::WriteAllText((Join-Path $App 'RELEASE.json'), $Manifest, $Encoding)
Remove-Item $TempDir -Recurse -Force
Write-Host "3/3 Updated to $SourceCommit. Database, documents, AI keys and login settings preserved." -ForegroundColor Green
Write-Host 'BIS-Pilot is starting. Closing its window stops the server and local database.'
if (-not $NoStart) { Start-Process $Launcher }
