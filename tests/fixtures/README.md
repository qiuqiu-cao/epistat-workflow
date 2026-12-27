# 离线 XPORT 夹具

`nhanes_demo_two_rows.xpt` 保留 CDC NHANES 2015–2016 `DEMO_I.xpt` 的原始 SAS XPORT 描述区及前两行公开记录，并按 XPORT 要求补齐 80 字节边界。夹具用于验证真实格式读取；不用于估计、抽样设计分析或替代完整数据。

来源：https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2015/DataFiles/DEMO_I.xpt

预期 SEQN 为 83732、83733；年龄为 62、53。测试本身不访问网络。

`nhanes_demo_zero_weight.xpt` 保留相同描述区及原始第 1、27 条记录（SEQN 83732、83758）。第二条属于仅访谈记录（RIDSTATR=1），其原始 WTMEC2YR 为严格 0。该夹具锁定零值解码行为，防止零被误读为 tiny-positive 而进入检查样本。
