# NYC 311 效率分析：Linux 虚拟机部署清单

本文档面向最终负责部署的组员。最终完整数据和 Spark/Hadoop 作业运行在 Linux 虚拟机中。

## 1. 最终运行环境

建议在虚拟机中确认：

```bash
python3 --version
spark-submit --version
java -version
hadoop version
hdfs dfs -ls /
```

需要：

- Python 3.10 或更高版本。
- `pandas`、`pyarrow`、`psutil`。
- Java 17 或与 Spark 匹配的 Java 版本。
- Apache Spark。
- Hadoop HDFS 和 YARN。
- Hadoop Streaming JAR。
- 单机或 YARN 集群。

安装 Python 依赖：

```bash
python3 -m pip install "pandas>=2.0" "pyarrow>=12.0" "psutil>=5.9"
```

Linux 虚拟机不需要：

```text
tools/hadoop-winutils/
winutils.exe
hadoop.dll
run_spark_local.ps1
```

这些文件只用于当前 Windows 开发环境，部署时可以忽略。

## 2. 项目目录与数据

将整个小组项目复制到虚拟机，例如：

```text
/opt/nyc311-project/
```

需要的分析输入：

```text
direction_4_resolution/*.parquet
```

该目录应包含完整多年数据，并与 `3_datapre` 的最终版本一致。

所有 Spark、Hadoop 和串行分析必须使用同一个数据快照：

```text
SNAPSHOT_DATE=YYYY-MM-DD
```

该日期必须来自最终原始数据下载或冻结日期，不能使用代码运行当天日期。

## 3. 串行基准

从项目根目录运行：

```bash
python3 4.2_efficiency_analysis/analyze_efficiency.py \
  --input-dir /data/nyc311/direction_4_resolution \
  --output-dir /data/nyc311/results/serial \
  --snapshot-date YYYY-MM-DD \
  --batch-size 100000 \
  --min-group-size 100
```

输出：

```text
analysis_report.md
analysis_report_en.md
completed_duration_summary.csv
efficiency_by_complaint_type.csv
efficiency_by_borough.csv
efficiency_by_agency.csv
backlog_summary.csv
data_quality_summary.json
```

## 4. Spark 输入准备

第 3 步生成的 Parquet 时间戳可能是纳秒精度，Spark 4.3 需要毫秒时间戳。先执行：

```bash
python3 4.2_efficiency_analysis/parallel/common/prepare_spark_input.py \
  --input-dir /data/nyc311/direction_4_resolution \
  --output-dir /data/nyc311/parallel/spark_input \
  --batch-size 100000
```

检查：

```bash
cat /data/nyc311/parallel/spark_input/_manifest.json
```

`input_rows` 和 `output_rows` 必须相等。

如果使用 YARN 且执行节点无法访问虚拟机本地目录，需要上传 HDFS：

```bash
hdfs dfs -mkdir -p /nyc311/parallel/spark_input
hdfs dfs -put -f /data/nyc311/parallel/spark_input/*.parquet \
  /nyc311/parallel/spark_input/
hdfs dfs -ls /nyc311/parallel/spark_input
```

## 5. 运行 Spark

### 本地多核模式

```bash
export INPUT_DIR=/data/nyc311/parallel/spark_input
export OUTPUT_DIR=/data/nyc311/results/spark
export SNAPSHOT_DATE=YYYY-MM-DD
export SPARK_MASTER="local[*]"
export SHUFFLE_PARTITIONS=16

bash 4.2_efficiency_analysis/parallel/spark/run_spark_linux.sh
```

### YARN Client 模式

```bash
export INPUT_DIR=hdfs:///nyc311/parallel/spark_input
export OUTPUT_DIR=/data/nyc311/results/spark
export SNAPSHOT_DATE=YYYY-MM-DD
export SPARK_MASTER=yarn
export SHUFFLE_PARTITIONS=64

bash 4.2_efficiency_analysis/parallel/spark/run_spark_linux.sh
```

也可以通过环境变量调整：

```bash
export DRIVER_MEMORY=4g
export EXECUTOR_MEMORY=4g
export NO_CACHE=0
```

Spark 输出：

```text
parallel_group_metrics.csv
parallel_duration_bins.csv
parallel_backlog_bins.csv
parallel_quality_summary.json
parallel_runtime.json
```

## 6. Hadoop 输入准备

导出可切分 JSONL：

```bash
python3 4.2_efficiency_analysis/parallel/common/export_hadoop_input.py \
  --input-dir /data/nyc311/direction_4_resolution \
  --output-dir /data/nyc311/parallel/hadoop_input \
  --rows-per-file 500000 \
  --batch-size 100000
```

检查：

```bash
cat /data/nyc311/parallel/hadoop_input/_manifest.json
```

上传 HDFS：

```bash
hdfs dfs -mkdir -p /nyc311/parallel/hadoop_input
hdfs dfs -put -f /data/nyc311/parallel/hadoop_input/*.jsonl \
  /nyc311/parallel/hadoop_input/
hdfs dfs -ls /nyc311/parallel/hadoop_input
```

## 7. 运行 Hadoop Streaming

选择不存在的 HDFS 输出目录：

```bash
export HDFS_INPUT=/nyc311/parallel/hadoop_input
export HDFS_OUTPUT=/nyc311/parallel/hadoop_output
export SNAPSHOT_DATE=YYYY-MM-DD
export NUM_REDUCERS=4

bash 4.2_efficiency_analysis/parallel/hadoop/run_streaming.sh
```

查看任务：

```bash
hdfs dfs -ls /nyc311/parallel/hadoop_output
```

将 reducer 输出取回虚拟机：

```bash
hdfs dfs -get /nyc311/parallel/hadoop_output \
  /data/nyc311/parallel/hadoop_reducer_output
```

整理为统一 CSV/JSON：

```bash
python3 4.2_efficiency_analysis/parallel/hadoop/collect_results.py \
  --input-dir /data/nyc311/parallel/hadoop_reducer_output \
  --output-dir /data/nyc311/results/hadoop \
  --snapshot-date YYYY-MM-DD
```

## 8. 三版本对账

```bash
python3 4.2_efficiency_analysis/parallel/compare_results.py \
  --spark-dir /data/nyc311/results/spark \
  --hadoop-dir /data/nyc311/results/hadoop \
  --serial-dir /data/nyc311/results/serial \
  --output-json /data/nyc311/results/parallel_comparison.json
```

必须检查：

```json
{
  "passed": true
}
```

如果失败，不要提交性能结果，先检查：

- 数据快照是否一致。
- Spark 和 Hadoop 输入行数是否一致。
- `SNAPSHOT_DATE` 是否一致。
- 是否有缺失的 reducer part 文件。
- 是否存在 `unique_key` 未正确去重的上游数据。

## 9. 性能实验

### 串行

```bash
python3 4.2_efficiency_analysis/parallel/benchmark/benchmark_runner.py \
  --label serial \
  --runs 3 \
  --warmup-runs 1 \
  --output-json /data/nyc311/results/benchmarks/serial.json \
  --command "python3 4.2_efficiency_analysis/analyze_efficiency.py --input-dir /data/nyc311/direction_4_resolution --output-dir /data/nyc311/results/serial --snapshot-date YYYY-MM-DD"
```

### Spark

```bash
python3 4.2_efficiency_analysis/parallel/benchmark/benchmark_runner.py \
  --label spark-yarn \
  --runs 3 \
  --warmup-runs 1 \
  --output-json /data/nyc311/results/benchmarks/spark-yarn.json \
  --command "INPUT_DIR=hdfs:///nyc311/parallel/spark_input OUTPUT_DIR=/data/nyc311/results/spark-yarn/{run} SNAPSHOT_DATE=YYYY-MM-DD SPARK_MASTER=yarn SHUFFLE_PARTITIONS=64 bash 4.2_efficiency_analysis/parallel/spark/run_spark_linux.sh"
```

### Hadoop

每次运行必须使用不同 HDFS 输出目录：

```bash
python3 4.2_efficiency_analysis/parallel/benchmark/benchmark_runner.py \
  --label hadoop-4-reducers \
  --runs 3 \
  --warmup-runs 1 \
  --output-json /data/nyc311/results/benchmarks/hadoop-4-reducers.json \
  --command "HDFS_INPUT=/nyc311/parallel/hadoop_input HDFS_OUTPUT=/nyc311/parallel/hadoop_output_{run} SNAPSHOT_DATE=YYYY-MM-DD NUM_REDUCERS=4 bash 4.2_efficiency_analysis/parallel/hadoop/run_streaming.sh"
```

正式性能数据至少包括：

```text
运行时间中位数
最小/最大运行时间
峰值内存
Worker 或 Mapper/Reducer 数量
Shuffle 数据量
输入和输出行数
结果是否正确
```

## 10. 多年全量数据注意事项

- 不能使用本地开发月份的耗时作为最终性能结论。
- 完整数据必须统一执行上游 `unique_key` 去重。
- 快照日期必须固定。
- 完整年份与当前未结束年份不能直接比较年度总量。
- Spark `shuffle.partitions` 应根据 VM CPU 数和数据量调整。
- Hadoop Reducer 数应根据分组规模和 Shuffle 数据量调整。
- 热点投诉类型和机构可能产生数据倾斜。
- 最终串行、Spark 和 Hadoop 应使用同一逻辑记录集。

## 11. 交付物

Linux 虚拟机最终应保留：

```text
serial results
spark results
hadoop results
parallel_comparison.json
benchmark JSON
中英文效率分析报告
Spark/Hadoop 运行日志
```

将这些文件传回项目目录后，再更新最终项目报告和展示材料。
