# 4.2 政府效率分析的 Spark 与 Hadoop 版本

本目录实现同一个政府处理效率分析的两种并行方案：

1. Apache Spark / PySpark。
2. Hadoop Streaming MapReduce。

两种实现都从第 3 步生成的 Direction 4 Resolution Analysis 数据出发，并复用同一份统计契约。

> **最终部署环境：Linux 虚拟机。**
> 完整的分步部署命令、HDFS/YARN 配置、输出收集和性能测试说明见：
> [DEPLOY_LINUX.md](DEPLOY_LINUX.md)

## 目录结构

```text
parallel/
├── common/
│   ├── parallel_contract.py
│   ├── parallel_output.py
│   ├── prepare_spark_input.py
│   └── export_hadoop_input.py
├── spark/
│   └── spark_efficiency.py
├── hadoop/
│   ├── mapper.py
│   ├── reducer.py
│   ├── collect_results.py
│   ├── local_simulation.py
│   ├── run_streaming.sh
│   └── run_streaming.ps1
├── benchmark/
│   └── benchmark_runner.py
├── tests/
│   └── test_parallel_contract.py
└── compare_results.py
```

## 共同统计口径

`common/parallel_contract.py` 是 Spark 和 Hadoop 共用的指标定义，负责：

- 解析 `created_date`、`closed_date` 和最后更新时间。
- 判断已完成请求与待处理候选。
- 计算快照截止时间。
- 判断 1、7、30 天观察资格和关闭窗口。
- 生成处理时长分桶。
- 生成积压年龄分桶。
- 产生投诉类型、Descriptor、Borough、Agency 等分组视图。
- 合并可累加的部分统计结果。
- 从共同直方图估计 P50、P75、P90、P95。

两种引擎不能分别修改这些定义。

## 核心指标

### 已完成请求

```text
created_date 有效
AND
closed_date 存在
AND
closed_date >= created_date
AND
resolution_hours 非空且不小于 0
```

### 待处理候选

```text
created_date 有效
AND
closed_date 缺失
```

### 关闭窗口

对于 1、7、30 天窗口：

```text
分母：截至快照时已经拥有完整观察窗口的请求
分子：分母中在该窗口内关闭的请求
```

### 分位数

并行版本使用共同细粒度直方图估计：

```text
P50、P75、P90、P95
```

输出字段以 `estimated_` 开头。当前串行版本保存全部完成时长并使用精确经验分位数，因此并行结果与串行分位数可能有少量差异。

计数、完成数、关闭窗口计数、分桶计数和积压计数应与串行版一致。

## Spark 版本

### 1. 准备 Spark 输入

当前 `3_datapre` 生成的时间列是 Parquet `TIMESTAMP(NANOS)`。Spark 4.3 当前 Windows 本地模式不能直接读取该类型，因此需要做一次轻量列式转换：

```powershell
python 4.2_efficiency_analysis/parallel/common/prepare_spark_input.py `
  --input-dir "path/to/direction_4_resolution" `
  --output-dir "path/to/spark_input" `
  --batch-size 100000
```

这个步骤：

- 不删除任何记录。
- 只投影分析所需字段。
- 只把三个时间字段转换为毫秒时间戳。
- 输出 Snappy Parquet。
- 独立记录转换耗时，不计入 Spark 核心计算时间。

### 2. Windows 本地 Spark 环境（虚拟机部署时可忽略）

本机当前使用 Spark 4.3.0、Java 21，并在项目本地准备 Hadoop 3.3.6 的 Windows 兼容文件：

```text
tools/hadoop-winutils/bin/winutils.exe
tools/hadoop-winutils/bin/hadoop.dll
```

本地运行时设置：

```powershell
$env:HADOOP_HOME = "E:\codex_files\cs5488-group\tools\hadoop-winutils"
$env:Path = "$env:HADOOP_HOME\bin;$env:Path"
$env:JAVA_TOOL_OPTIONS = "-Djava.library.path=$env:HADOOP_HOME\bin"
$env:PYSPARK_PYTHON = (Get-Command python).Source
$env:PYSPARK_DRIVER_PYTHON = $env:PYSPARK_PYTHON
```

**在 Linux 或集群环境下不需要 `winutils.exe`。**

### 3. 运行 Spark

Windows 本地环境可以直接使用封装脚本：

```powershell
powershell -File 4.2_efficiency_analysis/parallel/spark/run_spark_local.ps1 `
  -InputDir "path/to/spark_input" `
  -OutputDir "path/to/spark_results" `
  -SnapshotDate "2026-11-07" `
  -Master "local[2]" `
  -ShufflePartitions 8
```

等价的 `spark-submit` 命令为：

```powershell
spark-submit --master "local[2]" `
  --conf spark.driver.memory=2g `
  --conf spark.sql.adaptive.enabled=true `
  --conf spark.ui.enabled=false `
  4.2_efficiency_analysis/parallel/spark/spark_efficiency.py `
  --input-dir "path/to/spark_input" `
  --output-dir "path/to/spark_results" `
  --snapshot-date 2026-11-07 `
  --shuffle-partitions 8
```

参数：

| 参数                     | 作用                |
| ---------------------- | ----------------- |
| `--shuffle-partitions` | Spark Shuffle 分区数 |
| `--no-cache`           | 不缓存展开后的分析视图       |

Spark 会生成：

```text
parallel_group_metrics.csv
parallel_duration_bins.csv
parallel_backlog_bins.csv
parallel_quality_summary.json
parallel_runtime.json
```

## Hadoop Streaming 版本

### 1. 导出 Hadoop 输入

Hadoop Streaming 使用可切分的未压缩 JSONL：

```powershell
python 4.2_efficiency_analysis/parallel/common/export_hadoop_input.py `
  --input-dir "path/to/direction_4_resolution" `
  --output-dir "path/to/hadoop_input" `
  --rows-per-file 500000 `
  --batch-size 100000
```

导出后应检查 `_manifest.json` 中的行数与原 Direction 4 Parquet 行数一致。

### 2. 上传到 HDFS

```bash
hdfs dfs -mkdir -p /nyc311/parallel/input
hdfs dfs -put -f hadoop_input/*.jsonl /nyc311/parallel/input/
```

### 3. 提交 Hadoop Streaming

Linux/Hadoop 环境：

```bash
export HDFS_INPUT=/nyc311/parallel/input
export HDFS_OUTPUT=/nyc311/parallel/output
export SNAPSHOT_DATE=2026-11-07
export NUM_REDUCERS=4

bash 4.2_efficiency_analysis/parallel/hadoop/run_streaming.sh
```

Windows Hadoop 环境：

```powershell
powershell -File 4.2_efficiency_analysis/parallel/hadoop/run_streaming.ps1 `
  -InputPath "/nyc311/parallel/input" `
  -OutputPath "/nyc311/parallel/output" `
  -SnapshotDate "2026-11-07" `
  -Reducers 4
```

MapReduce 流程：

```text
Mapper
  → 每条记录产生多个分析分组 Key
  → Combiner 局部合并
  → Shuffle / Sort
  → Reducer 全局合并
```

Mapper 输出的统计值只包含可累加字段，因此同一份 `reducer.py` 可以用于 Combiner 和 Reducer。

### 4. 取回并整理结果

```bash
hdfs dfs -get /nyc311/parallel/output ./hadoop_reducer_output

python 4.2_efficiency_analysis/parallel/hadoop/collect_results.py \
  --input-dir ./hadoop_reducer_output \
  --output-dir ./hadoop_results \
  --snapshot-date 2026-11-07
```

收集器会生成与 Spark 相同结构的：

```text
parallel_group_metrics.csv
parallel_duration_bins.csv
parallel_backlog_bins.csv
parallel_quality_summary.json
```



## 三版本结果对账

运行：

```powershell
python 4.2_efficiency_analysis/parallel/compare_results.py `
  --spark-dir "path/to/spark_results" `
  --hadoop-dir "path/to/hadoop_results" `
  --serial-dir "path/to/serial_efficiency_results" `
  --output-json "path/to/parallel_comparison.json"
```

比较内容：

- Spark 与 Hadoop 的分组 Key 集合。
- 请求数、完成数、待处理数。
- 1/7/30 天关闭窗口计数。
- 状态一致性计数。
- 处理时长分桶和积压年龄分桶。
- Spark/Hadoop 总体结果与串行版计数。

分位数使用相同直方图算法，因此 Spark 与 Hadoop 可以近似精确比较；串行精确分位数只比较计数指标。

## 自动化测试

```powershell
python -m unittest discover `
  -s "4.2_efficiency_analysis/parallel/tests" -v
```

测试覆盖：

- 完成和待处理判断。
- 关闭窗口资格。
- 处理时长与积压分桶。
- Mapper 多分组输出。
- Reducer 合并。
- 直方图分位数。

## 性能测试

`benchmark_runner.py` 可以重复运行任意命令，并记录：

- 每次实际运行时间。
- 中位数、最小值和最大值。
- 进程树峰值内存。
- 命令退出状态。
- 标准输出和标准错误日志。

示例：

```powershell
python 4.2_efficiency_analysis/parallel/benchmark/benchmark_runner.py `
  --label spark-local-2 `
  --runs 3 `
  --warmup-runs 1 `
  --output-json "benchmark_results/spark-local-2.json" `
  --command "spark-submit ... "
```

命令中可以放入 `{run}` 占位符，运行器会为每次预热和正式运行替换成唯一标识，适合 Hadoop 必须使用不同输出目录的情况：

```text
--command "HDFS_INPUT=/nyc311/input HDFS_OUTPUT=/nyc311/output/{run} SNAPSHOT_DATE=2026-11-07 bash 4.2_efficiency_analysis/parallel/hadoop/run_streaming.sh"
```

串行版本示例：

```powershell
python 4.2_efficiency_analysis/parallel/benchmark/benchmark_runner.py `
  --label serial `
  --runs 3 `
  --warmup-runs 1 `
  --output-json "benchmark_results/serial.json" `
  --command "python 4.2_efficiency_analysis/analyze_efficiency.py --input-dir path/to/direction_4_resolution --output-dir path/to/serial_results --snapshot-date 2026-11-07"
```

正式性能实验必须使用：

- 同一个数据快照。
- 同一批记录。
- 相同快照日期。
- 相同分组和窗口口径。
- 相同 Worker/Reducer 数量。
- 预热后多次运行。

## 当前验证结果

本轮使用 2025 年 1 月 Direction 4 数据：

```text
输入记录：348,081
分析分组：1,406
```

完成情况：

- Spark 4.3.0 本地 `local[2]`：运行成功。
- Hadoop Mapper/Combiner/Reducer 全量单进程模拟：运行成功。
- Spark 与 Hadoop 的 1,406 个分组指标、时长分桶、积压分桶和质量计数：全部对账通过。
- Spark 与串行版的 168 个投诉类型、858 个投诉细分组合、5 个 Borough、14 个 Agency、172 个 Agency×投诉类型分组：全部逐组计数对账通过。
- Spark/Hadoop 总体计数、关闭窗口计数和积压计数与串行版：对账通过。

当前 Spark 本地运行约 21 秒，串行版约 8 秒。这只是一份单月数据上的开发验证，不代表多年全量数据性能，也不能作为最终 Spark 与 Hadoop 性能结论。
