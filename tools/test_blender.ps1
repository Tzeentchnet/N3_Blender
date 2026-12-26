[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BlenderPath,
    [string]$ArchivePath = '',
    [switch]$BuildArchive,
    [switch]$PrivateDeformation,
    [string]$CorpusRoot = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if ($ArchivePath) {
    # .NET resolves relative paths from the process directory, not Set-Location.
    $ArchivePath = $PSCmdlet.GetUnresolvedProviderPathFromPSPath($ArchivePath)
}
$dist = Join-Path $projectRoot 'dist'

if ($PrivateDeformation -and (-not $CorpusRoot -or $ArchivePath -or $BuildArchive)) {
    throw 'Private deformation requires an explicit corpus root and cannot build or install an archive'
}
if (-not $PrivateDeformation -and $CorpusRoot) {
    throw 'A corpus root is accepted only with the explicit private deformation switch'
}

if (-not (Test-Path -LiteralPath $BlenderPath -PathType Leaf)) {
    throw "Blender executable not found: $BlenderPath"
}

if ($PrivateDeformation) {
    $previousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $null = @(& python -B (Join-Path $PSScriptRoot 'check_manifest.py') --source-dir $projectRoot 2>&1)
        $manifestExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }
}
else {
    & python -B (Join-Path $PSScriptRoot 'check_manifest.py') --source-dir $projectRoot
    $manifestExitCode = $LASTEXITCODE
}
if ($manifestExitCode -ne 0) {
    throw 'Manifest check failed'
}
$manifestPath = Join-Path $projectRoot 'blender_manifest.toml'
$versionCommand = 'import sys, tomllib; from pathlib import Path; print(tomllib.loads(Path(sys.argv[1]).read_text(encoding=sys.argv[3]))[sys.argv[2]])'
if ($PrivateDeformation) {
    $previousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $versionOutput = @(& python -B -c $versionCommand $manifestPath 'version' 'utf-8' 2>&1)
        $versionExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }
    $versionLines = @($versionOutput | Where-Object { $_ -is [string] -and $_ -match '^\d+\.\d+\.\d+$' })
    $version = if ($versionLines.Count -eq 1) { $versionLines[0] } else { '' }
}
else {
    $version = & python -B -c $versionCommand $manifestPath 'version' 'utf-8'
    $versionExitCode = $LASTEXITCODE
}
if ($versionExitCode -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') {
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
    'N3_BLENDER_TEST_PROFILE',
    'N3_BLENDER_DEFORMATION_CORPUS'
)
$previousEnvironment = @{}
$profileCreated = $false
$privateExitCode = 0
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
    [Environment]::SetEnvironmentVariable(
        'N3_BLENDER_DEFORMATION_CORPUS',
        $(if ($PrivateDeformation) { $CorpusRoot } else { $null }),
        'Process'
    )

    if ($PrivateDeformation) {
        $previousErrorActionPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            $versionOutput = @(& $BlenderPath --version 2>&1)
            $blenderVersionExitCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $previousErrorActionPreference
        }
        $blenderVersion = @($versionOutput | Where-Object {
            $_ -is [string] -and $_ -match '^Blender 5\.2\.2(?:\s|$)'
        })
    }
    else {
        $blenderVersion = @(& $BlenderPath --version)
        $blenderVersionExitCode = $LASTEXITCODE
    }
    if ($blenderVersionExitCode -ne 0 -or $blenderVersion.Count -eq 0 -or
        [string]$blenderVersion[0] -notmatch '^Blender 5\.2\.2(?:\s|$)') {
        throw "Exactly Blender 5.2.2 is required; found: $($blenderVersion -join ' ')"
    }
    if (-not $PrivateDeformation) {
        Write-Host 'Using Blender 5.2.2 with an isolated profile'
    }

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
    elseif ($PrivateDeformation) {
        $testScript = Join-Path $PSScriptRoot 'blender_deformation_matrix.py'
        $prefix = 'N3_DEFORMATION_JSON:'
        $previousConsoleOut = [Console]::Out
        $previousConsoleError = [Console]::Error
        $previousErrorActionPreference = $ErrorActionPreference
        try {
            [Console]::SetOut([System.IO.TextWriter]::Null)
            [Console]::SetError([System.IO.TextWriter]::Null)
            try {
                # Windows PowerShell 5 otherwise turns redirected native stderr
                # into a terminating error before the exit code can be read.
                $ErrorActionPreference = 'Continue'
                $captured = @(
                    & $BlenderPath --background --factory-startup --python-exit-code 1 `
                        --python $testScript -- --private 2>&1
                )
                $privateExitCode = $LASTEXITCODE
            }
            catch {
                $captured = @()
                $privateExitCode = 2
            }
        }
        finally {
            $ErrorActionPreference = $previousErrorActionPreference
            [Console]::SetOut($previousConsoleOut)
            [Console]::SetError($previousConsoleError)
        }
        $reportLines = @(
            $captured | Where-Object {
                $_ -is [string] -and $_.StartsWith($prefix, [System.StringComparison]::Ordinal)
            }
        )
        $validReport = $false
        if ($reportLines.Count -eq 1) {
            $reportJson = $reportLines[0].Substring($prefix.Length)
            try {
                $report = ConvertFrom-Json -InputObject $reportJson
                $validReport = (
                    $report.schema -eq 'n3.blender-deformation-matrix' -and
                    $report.version -eq 1 -and
                    $report.status -in @('preview-regression-only', 'threshold-failure', 'incomplete') -and
                    $report.vertex_thresholds_applied -is [bool] -and
                    -not $report.vertex_thresholds_applied -and
                    $report.metre_approved -is [bool] -and
                    -not $report.metre_approved -and
                    $report.release_approved -is [bool] -and
                    -not $report.release_approved
                )
            }
            catch {
                $validReport = $false
            }
        }
        if (-not $validReport) {
            $reportJson = '{"failure":"runner-output","metre_approved":false,"release_approved":false,"schema":"n3.blender-deformation-matrix","status":"incomplete","version":1,"vertex_thresholds_applied":false}'
            $privateExitCode = 2
        }
        elseif ($privateExitCode -eq 0) {
            $privateExitCode = 2
        }
        Write-Output $reportJson
    }
    else {
        $testScript = Join-Path $PSScriptRoot 'blender_extension_smoke.py'
        $smokeArguments = @(
            if ($ArchivePath) {
                'installed'
                $ArchivePath
            }
            else {
                'source'
            }
        )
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
if ($PrivateDeformation -and $privateExitCode -ne 0) {
    exit $privateExitCode
}
