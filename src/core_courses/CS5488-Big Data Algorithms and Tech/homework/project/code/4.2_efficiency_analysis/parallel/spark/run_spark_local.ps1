param(
    [Parameter(Mandatory = $true)]
    [string]$InputDir,

    [Parameter(Mandatory = $true)]
    [string]$OutputDir,

    [Parameter(Mandatory = $true)]
    [string]$SnapshotDate,

    [string]$Master = "local[2]",
    [int]$ShufflePartitions = 8,
    [string]$DriverMemory = "2g",
    [switch]$NoCache
)

$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..\..")
$HadoopHome = Join-Path $RepoRoot "tools\hadoop-winutils"
$SparkSubmit = Get-Command spark-submit.cmd -ErrorAction Stop

if (-not (Test-Path (Join-Path $HadoopHome "bin\winutils.exe"))) {
    throw "winutils.exe was not found under $HadoopHome\bin"
}

$env:HADOOP_HOME = $HadoopHome
$env:Path = "$HadoopHome\bin;$env:Path"
$env:JAVA_TOOL_OPTIONS = "-Djava.library.path=$HadoopHome\bin"
$env:PYSPARK_PYTHON = (Get-Command python).Source
$env:PYSPARK_DRIVER_PYTHON = $env:PYSPARK_PYTHON

$ScriptPath = Join-Path $PSScriptRoot "spark_efficiency.py"

$Arguments = @(
    "--master", $Master,
    "--conf", "spark.driver.memory=$DriverMemory",
    "--conf", "spark.sql.adaptive.enabled=true",
    "--conf", "spark.ui.enabled=false",
    $ScriptPath,
    "--input-dir", $InputDir,
    "--output-dir", $OutputDir,
    "--snapshot-date", $SnapshotDate,
    "--shuffle-partitions", "$ShufflePartitions"
)

if ($NoCache) {
    $Arguments += "--no-cache"
}

& $SparkSubmit.Source @Arguments

if ($LASTEXITCODE -ne 0) {
    throw "Spark job failed with exit code $LASTEXITCODE"
}
