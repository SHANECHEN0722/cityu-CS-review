# 4.3.2 SARIMA 预测测试说明

本目录测试 ARIMA/SARIMA 预测的数据准备、时间切分和完整输出流程。

覆盖内容：

1. 季节朴素模型重复上一年度同月值。
2. 完整月份构建和部分月份排除。
3. 合成多年月度序列上的 SARIMA 拟合。
4. 时间顺序验证和滚动回测。
5. 下一年度 12 个月预测。
6. 输出文件完整性。

运行：

```powershell
python -m unittest discover `
  -s "4.3.2_temporal_analysis/forecasting/tests" -v
```

测试不读取真实完整数据。本地单月数据只用于验证数据不足保护；正式预测必须在 Linux VM 的 2020 年至今数据上运行。
