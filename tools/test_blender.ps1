[CmdletBinding()]
param(
    [string]$BlenderPath = 'D:\Blender Foundation\Blender 5.2\blender.exe',
    [string]$ArchivePath = '',
    [switch]$BuildArchive
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$dist = Join-Path $projectRoot 'dist'

if (-not (Test-Path -LiteralPath $BlenderPath -PathType Leaf)) {
    throw "Blender executable not found: $BlenderPath"
}

& python -B (Join-Path $PSScriptRoot 'check_manifest.py') --source-dir $projectRoot
if ($LASTEXITCODE -ne 0) {
    throw 'Manifest check failed'
}
$version = & python -B -c 'import sys, tomllib; from pathlib import Path; print(tomllib.loads((Path(sys.argv[1]) / "blender_manifest.toml").read_text(encoding="utf-8"))["version"])' $projectRoot
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') {
    throw 'Could not read the extension version'
}

[System.IO.Directory]::CreateDirectory($dist) | Out-Null
$distItem = Get-Item -LiteralPath $dist -Force
if (-not $distItem.PSIsContainer -or
    ($distItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
    throw 'dist must be a real directory, not a symlink or junction'
}

$releaseArchive = Join-Path $dist "n3_asset_tools-$version.zip"
if ($BuildArchive) {
    if ($ArchivePath -and
        [System.IO.Path]::GetFullPath($ArchivePath) -ine $releaseArchive) {
        throw "The release ZIP must be named $releaseArchive"
    }
    $ArchivePath = $releaseArchive
    $blenderTemporaryArchive = Join-Path $dist ".n3_asset_tools-$version.zip"
    if ((Test-Path -LiteralPath $ArchivePath) -or
        (Test-Path -LiteralPath $blenderTemporaryArchive)) {
        throw 'Refusing to overwrite an existing release ZIP or Blender build file'
    }
}
elseif ($ArchivePath) {
    $ArchivePath = [System.IO.Path]::GetFullPath($ArchivePath)
    if ([System.IO.Path]::GetDirectoryName($ArchivePath) -ine $dist) {
        throw 'The installed-extension smoke test only accepts a local ZIP in dist'
    }
    & python -B (Join-Path $PSScriptRoot 'check_extension_archive.py') `
        $ArchivePath --source-dir $projectRoot
    if ($LASTEXITCODE -ne 0) {
        throw 'Archive check failed before installation'
    }
}

$profileRoot = Join-Path $dist ("blender-smoke-" + [guid]::NewGuid().ToString('N'))
$environmentNames = @(
    'BLENDER_USER_CONFIG',
    'BLENDER_USER_SCRIPTS',
    'BLENDER_USER_DATAFILES',
    'BLENDER_USER_EXTENSIONS',
    'BLENDER_USER_RESOURCES',
    'BLENDER_SYSTEM_SCRIPTS',
    'BLENDER_SYSTEM_EXTENSIONS',
    'BLENDER_SYSTEM_DATAFILES',
    'BLENDER_SYSTEM_PYTHON',
    'PYTHONPATH',
    'PYTHONHOME',
    'PYTHONUSERBASE',
    'PYTHONDONTWRITEBYTECODE',
    'TEMP',
    'TMP',
    'TMPDIR',
    'N3_BLENDER_TEST_PROFILE'
)
$previousEnvironment = @{}
$profileCreated = $false
foreach ($name in $environmentNames) {
    $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

try {
    if (Test-Path -LiteralPath $profileRoot) {
        throw "Refusing to reuse an existing profile: $profileRoot"
    }
    New-Item -ItemType Directory -Path $profileRoot | Out-Null
    $profileCreated = $true
    $scratch = Join-Path $profileRoot 'scratch'
    New-Item -ItemType Directory -Path $scratch | Out-Null
    foreach ($resource in @('CONFIG', 'SCRIPTS', 'DATAFILES', 'EXTENSIONS', 'RESOURCES')) {
        [Environment]::SetEnvironmentVariable(
            "BLENDER_USER_$resource",
            (Join-Path $profileRoot ($resource.ToLowerInvariant())),
            'Process'
        )
    }
    foreach ($name in @(
        'BLENDER_SYSTEM_SCRIPTS', 'BLENDER_SYSTEM_EXTENSIONS',
        'BLENDER_SYSTEM_DATAFILES', 'BLENDER_SYSTEM_PYTHON',
        'PYTHONPATH', 'PYTHONHOME', 'PYTHONUSERBASE'
    )) {
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    foreach ($name in @('TEMP', 'TMP', 'TMPDIR')) {
        [Environment]::SetEnvironmentVariable($name, $scratch, 'Process')
    }
    [Environment]::SetEnvironmentVariable('PYTHONDONTWRITEBYTECODE', '1', 'Process')
    [Environment]::SetEnvironmentVariable('N3_BLENDER_TEST_PROFILE', $profileRoot, 'Process')

    $blenderVersion = @(& $BlenderPath --version)
    if ($LASTEXITCODE -ne 0 -or $blenderVersion.Count -eq 0 -or
        [string]$blenderVersion[0] -notmatch '^Blender 5\.2\.2(?:\s|$)') {
        throw "Exactly Blender 5.2.2 is required; found: $($blenderVersion -join ' ')"
    }
    Write-Host 'Using Blender 5.2.2 with an isolated profile'

    if ($BuildArchive) {
        & $BlenderPath --background --factory-startup --python-exit-code 1 `
            --command extension build --source-dir $projectRoot `
            --output-filepath $ArchivePath
        if ($LASTEXITCODE -ne 0) {
            throw "Blender extension build failed with exit code $LASTEXITCODE"
        }
        & python -B (Join-Path $PSScriptRoot 'check_extension_archive.py') `
            $ArchivePath --source-dir $projectRoot
        if ($LASTEXITCODE -ne 0) {
            throw 'The Blender-built archive failed source/archive verification'
        }
        Write-Host "Blender ZIP build and source/archive check passed: $ArchivePath"
    }
    else {
        $testScript = Join-Path $PSScriptRoot 'blender_extension_smoke.py'
        $smokeArguments = if ($ArchivePath) {
            @('installed', $ArchivePath)
        }
        else {
            @('source')
        }
        & $BlenderPath --background --factory-startup --python-exit-code 1 `
            --python $testScript -- @smokeArguments
        if ($LASTEXITCODE -ne 0) {
            throw "Blender smoke test failed with exit code $LASTEXITCODE"
        }
    }
}
finally {
    foreach ($name in $environmentNames) {
        [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name], 'Process')
    }
    if ($profileCreated -and (Test-Path -LiteralPath $profileRoot)) {
        Remove-Item -LiteralPath $profileRoot -Recurse -Force
    }
}
