$ErrorActionPreference = 'Stop'

$adapterRoot = $PSScriptRoot
$ifogsimRoot = Split-Path -Parent $adapterRoot
$expectedRevision = '5f68d3947e450d8d2b4af42670be819206be68c9'
$revision = (& git -C $ifogsimRoot rev-parse HEAD 2>$null)
if ($LASTEXITCODE -ne 0 -or $revision.Trim() -ne $expectedRevision) {
    throw "Expected iFogSim2 revision $expectedRevision at $ifogsimRoot."
}

$sourceRoot = Join-Path $ifogsimRoot 'src'
$mainRoot = Join-Path $adapterRoot 'src\main\java'
$buildRoot = Join-Path $adapterRoot 'build'
New-Item -ItemType Directory -Force $buildRoot | Out-Null

$sourceFiles = @(
    Get-ChildItem -Path $sourceRoot -Recurse -File -Filter '*.java' |
        ForEach-Object { $_.FullName }
    Get-ChildItem -Path $mainRoot -Recurse -File -Filter '*.java' |
        ForEach-Object { $_.FullName }
)
$sourceList = Join-Path $buildRoot 'sources.txt'
$sourceFiles | ForEach-Object { '"' + $_.Replace('\', '/') + '"' } |
    Set-Content -Path $sourceList -Encoding ASCII

$classpath = (Join-Path $ifogsimRoot 'jars\*') + ';' +
    (Join-Path $ifogsimRoot 'jars\commons-math3-3.5\*')
& javac -encoding UTF-8 -cp $classpath -d $buildRoot ('@' + $sourceList)
if ($LASTEXITCODE -ne 0) {
    throw "javac failed with exit code $LASTEXITCODE."
}

Write-Output "Compiled adapter and upstream iFogSim2 at $revision."
