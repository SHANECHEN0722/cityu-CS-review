# 并行测试说明

本目录测试 Spark 与 Hadoop 共用的统计契约，以及 Hadoop Mapper/Reducer 合并逻辑。

`test_parallel_contract.py` 覆盖：

1. 已完成请求和待处理候选判断。
2. 1/7/30 天观察窗口。
3. 处理时长和积压年龄分桶。
4. Mapper 对单条记录产生多个分析分组。
5. Combiner/Reducer 的可累加合并。
6. 直方图 P50/P90 估计。

运行：

```powershell
python -m unittest discover -s "4.2_efficiency_analysis/parallel/tests" -v
```

测试只使用模拟数据，不读取完整 NYC 311 数据集。
