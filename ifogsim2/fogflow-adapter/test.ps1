$ErrorActionPreference = 'Stop'

& (Join-Path $PSScriptRoot 'build.ps1')
if ($LASTEXITCODE -ne 0) {
    throw "Adapter build failed with exit code $LASTEXITCODE."
}

$adapterRoot = $PSScriptRoot
$ifogsimRoot = Split-Path -Parent $adapterRoot
$buildRoot = Join-Path $adapterRoot 'build'
$testRoot = Join-Path $adapterRoot 'src\test\java'
$testFiles = @(Get-ChildItem -Path $testRoot -Recurse -File -Filter '*.java' |
    ForEach-Object { $_.FullName })
$testList = Join-Path $buildRoot 'test-sources.txt'
$testFiles | ForEach-Object { '"' + $_.Replace('\', '/') + '"' } |
    Set-Content -Path $testList -Encoding ASCII

$classpath = $buildRoot + ';' + (Join-Path $ifogsimRoot 'jars\*') + ';' +
    (Join-Path $ifogsimRoot 'jars\commons-math3-3.5\*')
& javac -encoding UTF-8 -cp $classpath -d $buildRoot ('@' + $testList)
if ($LASTEXITCODE -ne 0) {
    throw "Adapter test compilation failed with exit code $LASTEXITCODE."
}

& java -cp $classpath com.fogflow.ifogsim.adapter.MetricSerializerTest
if ($LASTEXITCODE -ne 0) {
    throw "Metric serializer tests failed with exit code $LASTEXITCODE."
}

& python -m unittest discover -s (Join-Path $adapterRoot 'tests') -p 'test_*.py'
if ($LASTEXITCODE -ne 0) {
    throw "Adapter process tests failed with exit code $LASTEXITCODE."
}
