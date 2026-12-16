param(
    [Parameter(Mandatory = $true)]
    [string]$InputPath,

    [Parameter(Mandatory = $true)]
    [string]$OutputPath,

    [Parameter(Mandatory = $true)]
    [string]$SnapshotDate,

    [int]$Reducers = 4
)

$ErrorActionPreference = "Stop"

$Hadoop = Get-Command hadoop -ErrorAction Stop

if (-not $env:HADOOP_HOME) {
    throw "HADOOP_HOME is not set."
}

$StreamingJar = Get-ChildItem `
    -Path (Join-Path $env:HADOOP_HOME "share\hadoop\tools\lib") `
    -Filter "hadoop-streaming-*.jar" |
    Select-Object -First 1

if (-not $StreamingJar) {
    throw "Hadoop Streaming JAR was not found."
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$CommonDir = Join-Path (Split-Path -Parent $ScriptDir) "common"

& $Hadoop.Source jar $StreamingJar.FullName `
    -D "mapreduce.job.name=NYC311-Efficiency-$SnapshotDate" `
    -D "mapreduce.job.reduces=$Reducers" `
    -files "$ScriptDir\mapper.py,$ScriptDir\reducer.py,$CommonDir\parallel_contract.py" `
    -cmdenv "NYC311_SNAPSHOT_DATE=$SnapshotDate" `
    -cmdenv "PYTHONIOENCODING=utf-8" `
    -mapper "python mapper.py" `
    -combiner "python reducer.py" `
    -reducer "python reducer.py" `
    -input $InputPath `
    -output $OutputPath
