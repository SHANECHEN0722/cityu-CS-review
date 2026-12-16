# 4.3.2 时序分析测试说明

本目录测试时序聚合的核心口径，不读取完整 NYC 311 数据。

`test_temporal_engine.py` 覆盖：

1. 日、星期和小时聚合能够与总记录数对账。
2. Top 投诉类型加 `Other` 后能够与月度总数对账。
3. 完整月份与部分月份标记。
4. 无效 `created_date` 被排除。
5. 晚于快照日期的记录被排除。
6. 高需求日期的滚动 MAD 和稳健 Z 分数不会因窗口初始空值变成 NaN。

运行：

```powershell
python -m unittest discover -s "4.3.2_temporal_analysis/tests" -v
```
