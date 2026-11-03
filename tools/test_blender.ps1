param(
    [string]$BlenderPath = 'D:\Blender Foundation\Blender 5.2\blender.exe'
)

$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $BlenderPath -PathType Leaf)) {
    throw "Blender executable not found: $BlenderPath"
}

$profileRoot = Join-Path `
    ([System.IO.Path]::GetTempPath()) `
    ("n3-blender-test-" + [guid]::NewGuid().ToString('N'))
$environmentNames = @(
    'BLENDER_USER_CONFIG',
    'BLENDER_USER_SCRIPTS',
    'BLENDER_USER_DATAFILES',
    'N3_BLENDER_TEST_PROFILE'
)
$previousEnvironment = @{}

foreach ($name in $environmentNames) {
    $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable(
        $name,
        'Process'
    )
}

try {
    New-Item -ItemType Directory -Path $profileRoot | Out-Null
    [Environment]::SetEnvironmentVariable(
        'BLENDER_USER_CONFIG',
        (Join-Path $profileRoot 'config'),
        'Process'
    )
    [Environment]::SetEnvironmentVariable(
        'BLENDER_USER_SCRIPTS',
        (Join-Path $profileRoot 'scripts'),
        'Process'
    )
    [Environment]::SetEnvironmentVariable(
        'BLENDER_USER_DATAFILES',
        (Join-Path $profileRoot 'datafiles'),
        'Process'
    )
    [Environment]::SetEnvironmentVariable(
        'N3_BLENDER_TEST_PROFILE',
        $profileRoot,
        'Process'
    )

    $testScript = [System.IO.Path]::GetFullPath(
        (Join-Path $PSScriptRoot '..\tests\blender_smoke.py')
    )
    & $BlenderPath `
        --background `
        --factory-startup `
        --python $testScript
    if ($LASTEXITCODE -ne 0) {
        throw "Blender smoke test failed with exit code $LASTEXITCODE"
    }
}
finally {
    foreach ($name in $environmentNames) {
        [Environment]::SetEnvironmentVariable(
            $name,
            $previousEnvironment[$name],
            'Process'
        )
    }
    if (Test-Path -LiteralPath $profileRoot) {
        Remove-Item -LiteralPath $profileRoot -Recurse -Force
    }
}
