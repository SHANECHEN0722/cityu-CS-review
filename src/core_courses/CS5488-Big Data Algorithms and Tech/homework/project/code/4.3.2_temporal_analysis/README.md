# NYC 311 时序特征分析

本目录是第四阶段 4.3 的子模块 **4.3.2 时序分析**，包括六项分析：

1. 长期请求趋势。
2. 月度季节性。
3. 星期周期。
4. 小时周期。
5. Top 10 投诉类型的月份分布和季节性。
6. 明显高需求日期。

本模块只做描述性时序分析，不做预测、因果推断、STL 分解或需求—效率滞后相关。

## 输入

主要输入：

```text
direction_2_temporal/*.parquet
```

支持传入 `direction_2_temporal` 本身，或包含该目录的父目录。

必要字段：

```text
unique_key
complaint_type
agency
borough_clean
created_date
```

年月、星期和小时会从 `created_date` 重新推导，避免依赖旧派生字段。

数据应按上游方向数据集生成规则完成全局 `unique_key` 去重。本模块不会重新清洗或全局去重。

## 运行

Linux 或 Windows：

```bash
python3 4.3.2_temporal_analysis/analyze_temporal.py \
  --input-dir /data/nyc311/direction_2_temporal \
  --output-dir /data/nyc311/results/temporal \
  --snapshot-date YYYY-MM-DD \
  --batch-size 100000 \
  --top-n-complaints 10
```

Windows PowerShell：

```powershell
python 4.3.2_temporal_analysis/analyze_temporal.py `
  --input-dir "path/to/direction_2_temporal" `
  --output-dir "path/to/temporal_results" `
  --snapshot-date 2026-11-07 `
  --batch-size 100000 `
  --top-n-complaints 10
```

`snapshot_date` 必须是最终数据的实际冻结日期，而不是代码运行日期。晚于该日期的记录会从分析中排除，并记录在质量报告。

## 时间口径

- 使用 NYC 本地墙上时间。
- 不将 `created_date` 转成 UTC 后再统计小时。
- 早期和晚期的不完整月份会标记为部分月份。
- 部分月份保留在月度请求量中，但不进入月度季节性平均值。
- 同比只用于最新年份和上一个年份的相同起止日期范围。

## 输出

### 覆盖与质量

| 文件 | 内容 |
|---|---|
| `temporal_coverage_summary.json` | 数据起止日期、完整月份、部分月份、请求总数 |
| `temporal_data_quality.json` | 无效日期、未来日期、批次内重复键等 |
| `temporal_monthly_coverage.csv` | 每月覆盖天数、请求数、日均值、完整月份标记 |
| `temporal_yearly_counts.csv` | 每年请求数和观察天数 |

### 长期趋势

| 文件 | 内容 |
|---|---|
| `temporal_daily_trend.csv` | 每日请求量、7 天和 30 天移动平均 |
| `temporal_monthly_trend.csv` | 每月请求量和日均请求量 |
| `temporal_yoy_same_period.csv` | 最新年份与上一年度同期比较 |

### 月度季节性

| 文件 | 内容 |
|---|---|
| `temporal_month_of_year_profile.csv` | 1–12 月平均每日请求量和季节性指数 |
| `temporal_year_month_heatmap.csv` | 年份月份 × 请求量，可直接转为热力图 |

季节性指数：

```text
某月完整月份平均每日请求量
/
全部完整月份平均每日请求量
```

### 星期与小时周期

| 文件 | 内容 |
|---|---|
| `temporal_weekday_profile.csv` | 星期请求量、日均值和占比 |
| `temporal_workday_weekend_comparison.csv` | 工作日、周末日均值和比例 |
| `temporal_hour_profile.csv` | 0–23 点请求量和占比 |
| `temporal_weekday_hour_heatmap.csv` | 星期 × 小时聚合 |
| `temporal_peak_hours.csv` | 请求量最高的三个小时 |

### 投诉类型时间变化

| 文件 | 内容 |
|---|---|
| `temporal_top_complaint_monthly.csv` | Top 10 投诉类型加 Other 的每月请求量 |
| `temporal_top_complaint_seasonal_profile.csv` | Top 10 类型的 1–12 月季节性 |
| `temporal_complaint_month_heatmap.csv` | Top 投诉类型 × 年份月份的宽表 |

### 高需求日期

`temporal_high_demand_days.csv` 中的高需求判定使用：

```text
前 30 天滚动中位数
前 30 天滚动 MAD
robust_z_score
当天请求量 / 滚动中位数
```

默认满足以下任一条件：

```text
robust_z_score >= 3.5
OR
count_to_median_ratio >= 1.5
```

历史基线不包含当天，至少需要 14 天有效历史。没有高需求日期时，CSV 仍保留字段表头。

## 报告

每次运行生成：

```text
temporal_analysis_report.md
temporal_analysis_report_en.md
```

中文和英文报告使用相同的计算结果。

## 测试

```powershell
python -m unittest discover -s "4.3.2_temporal_analysis/tests" -v
```

测试覆盖：

- 日、星期、小时和投诉类型月度计数对账。
- 完整月份与部分月份标记。
- 无效 `created_date` 排除。
- 晚于快照日期的数据排除。

## 当前验证

已使用 2025 年 1 月 Direction 2 数据完成验证：

```text
输入记录：348,180
有效请求：348,180
分析耗时：约 2.4 秒
```

日、月、年、星期和小时聚合全部与总记录数对账一致。

当前只有一个月数据，因此：

- 月度季节性只有一个月份。
- 上一年度同期数据不存在。
- 高需求检测的 30 天基线只能使用 2025 年 1 月数据。

完整多年数据进入后，重新运行命令即可生成正式结果，无需修改代码。

## 后续可视化

本阶段输出的是绘图数据。第五阶段可以直接使用：

- 每日请求量和移动平均折线图。
- 年份 × 月份热力图。
- 星期 × 小时热力图。
- Top 投诉类型堆叠面积图。
- 投诉类型 × 月份热力图。
- 高需求日期标记图。
