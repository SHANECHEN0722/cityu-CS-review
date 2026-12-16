# 4.3.2 SARIMA 月度预测

本目录为 NYC 311 4.3.2 时序分析增加独立的下一年度请求量预测。现有描述性时序分析保持不变。

## 预测目标

主目标：

```text
预测下一年度每个月的日均请求量
```

再转换为：

```text
预测月请求量 =
预测月日均请求量 × 当月天数
```

最终汇总目标年份 1–12 月请求量。

## 依赖

```bash
python3 -m pip install \
  "pandas>=2.0" \
  "numpy" \
  "statsmodels>=0.14"
```

Linux VM 当前环境已验证：

```text
statsmodels 0.14.5
pandas 2.3.3
numpy 2.5.3
```

## 输入

```text
direction_2_temporal/*.parquet
```

必要字段：

```text
unique_key
created_date
```

只使用完整自然月。以下月份不会进入训练：

- 数据开始或结束月份不完整。
- 当前尚未结束月份。
- 完整月份但完全没有记录的缺口月份。

## 运行

```bash
python3 4.3.2_temporal_analysis/forecasting/analyze_arima.py \
  --input-dir /data/nyc311/direction_2_temporal \
  --output-dir /data/nyc311/results/arima \
  --snapshot-date YYYY-MM-DD \
  --target-year 2027 \
  --minimum-history-months 36 \
  --validation-months 12 \
  --rolling-folds 3 \
  --recent-window-months 60
```

如不指定 `--target-year`，默认使用最后一个完整年份的下一年。

## 训练窗口

模块会比较：

1. `full_history`
   - 从数据开始到最后一个完整月份。

2. `post_2022`
   - 从 2022-01 开始，减少 2020–2021 年异常期影响。

3. `recent_60m`
   - 最近 60 个完整月份。

只保留满足最少历史月份要求的窗口。

## 基线模型

每个训练窗口都计算：

```text
seasonal_naive
same_month_mean
```

### Seasonal Naive

预测值使用最近一个相同自然月的值。

### Same-Month Mean

预测值使用历史相同自然月的平均值。

SARIMA 必须通过样本外验证与这些基线比较。如果基线表现更好，最终会选择基线，不会强行使用 SARIMA。

## SARIMA 候选

固定低阶候选：

```text
SARIMA(1, 1, 1)(0, 1, 1, 12)
SARIMA(0, 1, 1)(0, 1, 1, 12)
SARIMA(1, 1, 0)(0, 1, 0, 12)
SARIMA(1, 1, 1)(1, 1, 1, 12)
```

变换：

```text
raw
log1p
```

模型参数范围较小，避免月度小样本上的大规模自动搜索和过拟合。

## 时间验证

不使用随机训练集和测试集。

默认：

```text
最后 12 个完整月份 → 验证集
验证集之前的数据 → 训练集
```

评价指标：

```text
MAE
RMSE
sMAPE
```

选择顺序主要依据验证 sMAPE，其次依据 MAE。

选中方法后，再执行 3 轮滚动回测：

```text
逐步向前移动验证窗口
每轮重新训练并预测未来 12 个月
```

## 模型诊断

输出：

- ADF 检验。
- KPSS 检验。
- ACF/PACF 数据。
- AIC、AICc、BIC。
- Ljung-Box 残差检验。
- 参数数量、训练时间、收敛状态。

`statsmodels` 在部分有效模型上可能返回收敛警告。模块保留该警告，不会隐藏；模型仍必须通过样本外验证，才可能被选中。

## 预测

如果最后一个完整月份是 2026-10，目标年份为 2027：

```text
预测范围：2026-11 至 2027-12
最终报告：2027-01 至 2027-12
```

月度预测包含：

- 预测日均请求量。
- 当月天数。
- 预测请求量。
- 80% 预测区间。
- 95% 预测区间。

年度预测包含：

- 年度请求量。
- 年度预测区间。
- 最高预测月份。
- 最低预测月份。

年度区间通过月度区间求和得到，属于近似年度区间，没有表示所有月份误差之间的完整联合分布。

## 输出

```text
arima_monthly_series.csv
arima_data_quality.json
arima_stationarity_tests.csv
arima_acf_pacf.csv
arima_model_candidates.csv
arima_backtest_metrics.csv
arima_residual_diagnostics.csv
arima_forecast_monthly.csv
arima_forecast_annual.csv
arima_selected_model.json
arima_forecast_report.md
arima_forecast_report_en.md
arima_manifest.json
```

`arima_monthly_series.csv` 同时保留部分月份和完整月份，并通过完整月份标记说明哪些记录进入模型。

## 数据不足

如果完整月份少于 `--minimum-history-months`：

- 不拟合 ARIMA。
- 不输出伪造预测。
- 仍输出数据覆盖、月份完整性和质量报告。
- `arima_selected_model.json` 记录 `insufficient_history`。

当前本地只有 2025 年 1 月完整数据，因此本地运行会正确跳过预测。

## 测试

```bash
python3 -m unittest discover \
  -s "4.3.2_temporal_analysis/forecasting/tests" \
  -v
```

测试覆盖：

- 完整月份与部分月份判断。
- 季节朴素基线。
- 合成多年数据的 SARIMA 拟合。
- 时间留出验证和滚动回测。
- 下一年 12 个月预测。
- 全部预测输出文件。

## 最终运行

Linux VM 包含 2020 年至今完整数据，可在正式数据准备好后运行：

```bash
python3 4.3.2_temporal_analysis/forecasting/analyze_arima.py \
  --input-dir /data/nyc311/direction_2_temporal \
  --output-dir /data/nyc311/results/arima \
  --snapshot-date YYYY-MM-DD \
  --target-year 2027
```

正式报告必须基于 Linux VM 的完整数据运行结果，本地单月结果只用于验证保护逻辑。
