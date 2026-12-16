# NYC 311 政府处理效率分析

本目录实现小组主题中的 针对处理效率相关 分析，对应四个任务：

1. 已完成请求的解决时长分析。
2. 不同投诉类型的解决效率比较。
3. 不同 Borough 或 Agency 的解决效率比较。
4. 尚未关闭请求的积压情况分析。

本阶段只分析数据，不重新执行清洗、日期修复或全局去重。这些操作由 `3_datapre` 完成。
每次运行会同时生成内容对应的中文和英文 Markdown 报告。

## 输入

主要输入是：

```text
direction_4_resolution/*.parquet
```

脚本也接受包含 `direction_4_resolution` 的父目录，例如：

```text
NYC311_Data/efficiency_validation/directions
```

必要字段：

```text
unique_key
complaint_type
descriptor
agency
agency_name
status
created_date
closed_date
resolution_action_updated_date
borough_clean
year_month
has_closed_date
is_pending
resolution_hours
```

如果输入缺少必要字段，程序会停止并列出缺少的字段。

## 运行

在项目根目录执行：

```powershell
python 4.2_efficiency_analysis/analyze_efficiency.py `
  --input-dir "NYC311_Data/efficiency_validation/directions/direction_4_resolution" `
  --output-dir "NYC311_Data/efficiency_validation/efficiency_results" `
  --snapshot-date 2026-11-07 `
  --batch-size 100000 `
  --min-group-size 100
```

参数说明：

| 参数                 | 含义                         |
| ------------------ | -------------------------- |
| `--input-dir`      | Direction 4 Parquet 目录或父目录 |
| `--output-dir`     | 分析结果目录                     |
| `--snapshot-date`  | 数据快照日期，使用 `YYYY-MM-DD`     |
| `--batch-size`     | PyArrow 每批扫描记录数            |
| `--min-group-size` | 分组排名的已完成样本阈值               |

`--snapshot-date` 必须显式提供。积压年龄以该日期当天结束时刻作为截止时间：

```text
snapshot_cutoff_exclusive = snapshot_date + 1 day
```

例如输入 `2026-11-07`，实际计算截止时间为：

```text
2026-11-08T00:00:00
```

`snapshot_date` 应填写原始数据实际下载或冻结的日期，而不是代码运行日期。
这样既保证重新运行时结果可复现，也能避免把当前系统时间误当作数据更新时间。

## 核心统计口径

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

待处理候选主要根据关闭时间判断，不根据 `status` 判断。`status` 用于单独检查状态与时间的一致性。

### 完成率

```text
completed_requests / total_requests
```

分母包含待处理请求，因此完成率表示在数据快照时已经具有关闭时间的比例。

### 1 天、7 天、30 天关闭率

对窗口 `D`：

```text
分母 = 截至快照时已经拥有 D 天观察时间的请求
分子 = 分母中在 D 天内关闭的请求
```

刚创建的请求如果还没有足够的观察时间，不会进入对应窗口的分母。这样可以避免右删失偏差。

### 处理时长分位数

分析只使用已完成请求的 `resolution_hours`，输出：

```text
p50
p75
p90
p95
```

分位数由各分组全部有效时长计算。为了降低大体量数据的峰值内存，时长样本以 `float32` 保存，可能出现很小的精度差异。

## 四个任务的实现

### 任务 1：已完成请求的解决时长

代码位置：

```text
efficiency_engine.py
```

主要方法：

```text
GroupMetricAccumulator.observe()
GroupMetricAccumulator.finalize()
```

输出：

```text
completed_duration_summary.csv
completed_duration_bins.csv
```

统计内容：

```text
完成数量
平均时长
标准差
最短和最长时长
p50、p75、p90、p95
处理时长区间分布
```

### 任务 2：不同投诉类型的解决效率

分组字段：

```text
complaint_type
complaint_type + descriptor
```

输出：

```text
efficiency_by_complaint_type.csv
efficiency_by_descriptor.csv
```

每组包含：

```text
请求总数
已完成数量
待处理数量
完成率
处理时长均值与分位数
1、7、30 天关闭率
sample_sufficient
```

`sample_sufficient` 根据已完成请求数是否达到 `--min-group-size` 计算。小样本组仍在 CSV 中，但不会进入 Markdown 排名。

### 任务 3：不同 Borough 或 Agency 的解决效率

分组字段：

```text
borough_clean
agency + agency_name
agency + agency_name + complaint_type
```

输出：

```text
efficiency_by_borough.csv
efficiency_by_agency.csv
efficiency_by_agency_and_complaint.csv
```

机构总排名可能受到业务类型构成影响，因此额外的
`efficiency_by_agency_and_complaint.csv` 可用于在同一投诉类型内部比较机构效率。

### 任务 4：尚未关闭请求的积压

积压年龄：

```text
pending_age_hours = snapshot_cutoff - created_date
```

积压年龄区间：

```text
0-7 days
8-30 days
31-90 days
91-365 days
over 365 days
```

待处理请求的停滞时长：

```text
inactivity_hours = snapshot_cutoff - resolution_action_updated_date
```

该字段只在最后更新时间有效、且不早于创建时间时计算。它是“最后处理活动后经过的时间”，不是首次响应时间。

输出：

```text
backlog_summary.csv
backlog_age_buckets.csv
backlog_by_complaint_type.csv
backlog_by_borough.csv
backlog_by_agency.csv
backlog_by_created_month.csv
status_consistency_summary.csv
```

## 输出文件

| 文件                                       | 内容              |
| ---------------------------------------- | --------------- |
| `analysis_report.md`                     | 四个任务的中文分析报告     |
| `analysis_report_en.md`                  | 四个任务的英文分析报告     |
| `data_quality_summary.json`              | 数据质量、状态一致性和统计口径 |
| `completed_duration_summary.csv`         | 整体处理时长统计        |
| `completed_duration_bins.csv`            | 处理时长区间分布        |
| `efficiency_by_complaint_type.csv`       | 投诉类型效率          |
| `efficiency_by_descriptor.csv`           | 投诉类型与具体问题细分效率   |
| `efficiency_by_borough.csv`              | Borough 效率      |
| `efficiency_by_agency.csv`               | Agency 效率       |
| `efficiency_by_agency_and_complaint.csv` | Agency × 投诉类型效率 |
| `backlog_summary.csv`                    | 总体积压统计          |
| `backlog_age_buckets.csv`                | 积压年龄分桶          |
| `backlog_by_complaint_type.csv`          | 投诉类型积压          |
| `backlog_by_borough.csv`                 | Borough 积压      |
| `backlog_by_agency.csv`                  | Agency 积压       |
| `backlog_by_created_month.csv`           | 按创建月份统计的积压      |
| `status_consistency_summary.csv`         | 状态与关闭时间一致性      |
| `analysis_manifest.json`                 | 输入、参数和输出文件清单    |

CSV 文件可以直接作为第 5 步绘图的数据源。

## 数据质量检查

分析阶段会记录：

```text
closed_status_without_closed_date
non_closed_status_with_closed_date
missing_status_with_closed_date
missing_group_key__<group_name>
closed_before_created
negative_duration
closed_date_without_duration
created_after_snapshot_cutoff
duplicate_unique_key_within_batch
```

全局 `unique_key` 去重由 `3_datapre` 的 SQLite 去重步骤完成。本分析不会重复执行昂贵的全局去重，只检查每个 Scanner Batch 内是否仍有重复键。

## 自动对账

`efficiency_engine.py` 中的 `validate_results()` 会在写出结果前检查：

```text
已处理记录数是否等于 Parquet 总行数
已完成数量与待处理数量是否没有重叠
处理时长分桶之和是否等于已完成请求
积压分桶是否没有超过待处理请求
每个关闭窗口的分子是否不大于分母
投诉类型和各区域分组是否能够与总体数据对账
```

其中任何一项不一致都会终止程序，不会写出看似完整的错误结果。

## 自动化测试

从项目根目录运行：

```powershell
python -m unittest discover -s "4.2_efficiency_analysis/tests" -v
python -m unittest discover -s "4.2_efficiency_analysis/parallel/tests" -v
```

测试覆盖：

1. 已完成和待处理请求的语义。
2. 关闭时间早于创建时间的异常记录。
3. 状态为 Closed 但关闭时间缺失。
4. 1/7/30 天关闭率的右删失分母。
5. 积压年龄分桶和最后更新时间缺失。

## Spark 与 Hadoop MapReduce 版本

并行实现已放在：

```text
parallel/
```

完整运行说明见：

[parallel/README.md](parallel/README.md)

**最终完整数据集和并行作业将在 Linux 虚拟机中运行。**
负责部署的组员应优先阅读：

[parallel/DEPLOY_LINUX.md](parallel/DEPLOY_LINUX.md)

当前已经提供：

- PySpark 4.3 版本。
- Hadoop Streaming Mapper、Combiner、Reducer。
- Spark 输入格式适配。
- Hadoop JSONL 输入导出。
- Hadoop 结果收集器。
- 三版本结果对账脚本。
- 重复运行和峰值内存测试工具。

当前 Python 串行版本继续作为正确性基准。并行版本保持以下口径完全相同：

```text
同一份 Direction 4 输入
同一 snapshot_date
同一组已完成/待处理条件
同一组 1/7/30 天窗口
同一组分组字段
同一组结果输出
```

MapReduce 和 Spark 使用同一个 `parallel_contract.py`，中位数和 P90 使用相同的细粒度直方图估计。

并行性能比较时应使用相同输入、相同机器或集群，并至少包含一次预热和多次运行。运行时间之外，还可以记录 CPU、内存和输出正确性。

Spark 与 Hadoop 推导逻辑已在当前完整月份数据上对账通过。由于本机尚未安装 Hadoop/WSL 发行版，Hadoop Mapper/Combiner/Reducer 通过全量单进程模拟完成功能验证，实际 HDFS 作业仍需在 Hadoop 集群或 Linux 环境运行并记录性能。

## 当前验证数据

目前已使用 2025 年 1 月完整数据完成端到端验证：

```text
Direction 4 记录数：348,081
已完成请求：345,488
待处理候选：2,593
```

该结果只代表当前可用月份，不是完整 2025–Present 数据的最终结论。完整数据生成后，只需重新运行命令或集成到统一流水线。
