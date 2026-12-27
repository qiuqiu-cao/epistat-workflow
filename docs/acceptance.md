# 第一阶段验收记录

验收日期：2026-10-07，Asia/Shanghai。全部结论针对当前交付及当前机器；模拟和真实数据结果均为 **DEMONSTRATION — not publication evidence**。

## 已完成交付

| 目标 | 实际交付与证据 |
| --- | --- |
| Python 编排 + R 统计 | `src/epistat/`，六个命令 `doctor`、`new-study`、`literature`、`simulate`、`analyze`、`report`；每项研究配置、文献、方案和结果独立 |
| 可恢复环境、中文路径 | 项目 `.venv`、`.r-library`、`requirements.lock`、`renv.lock`；已成功执行 `scripts/bootstrap.py --restore`；Python 3.13.7、R 4.4.1；当前中文目录下 R 与 CLI 实际运行成功 |
| 模拟、分析和报告链路 | 单个 `simulate --profile demo` 命令完成 6 场景 × 100 重复；每重复 5 方法（含无缺失参考），共 3,000 方法尝试，全部成功；CSV、PNG、矢量 PDF、Markdown 和 HTML 均已生成 |
| 固定种子复跑 | 两个完整演示的 600 个 checkpoint、3,000 条方法记录逐项相等，仅排除 `elapsed_seconds`；真值、估计、设计方差、自由度、区间、覆盖状态、缺失掩码比例及插补诊断均一致 |
| 断点恢复 | 最终 smoke 的 CLI 恢复返回 0，18 个已完成 checkpoint 的 SHA-256 全部不变；另有中断后补算、损坏记录重算和签名拒绝的测试 |
| 数据读取和抽样检查 | NHANES DEMO_I、BPX_I、BMX_I 实际下载并解析，SEQN 一对一合并，原始 SHA-256、缺失审计、15 层/30 PSU、MEC 权重与亚总体分析已核对 |
| 核心统计验证 | 69 项 pytest 通过；独立 R 参考核对权重、有限总体真值、设计系数与方差、亚总体方差、有限自由度 t 区间及 MI 合并 |
| 前沿研究材料 | 三个候选问题、创新证据矩阵、中英文推荐方案、图表规范、写作流程、结果—论断表；所有候选创新均标记未核实 |
| 文献与证据 | 33 条去重 PubMed 记录 + 4 条官方/出版方核实来源；37 条合并 BibTeX/RIS；检索式、日期、截断信息、筛选矩阵和局部论断位置均保存 |

操作入口见 [README](../README.md)；固定交付入口见 [结果与研究材料](../studies/survey_missingness/reports/README.md)。

## 实际保留的运行

| 运行 | 用途 | 结果 |
| --- | --- | --- |
| `20261007T195251704571_simulate_demo` | 完整模拟演示 | 600 个模拟重复、3,000 方法尝试；无方法失败 |
| `20261007T195925714640_analyze_public` | 修正 XPT 零值读取后的真实数据分析 | 四种方法均成功；未知真实参数，不计算覆盖率 |
| `20261007T200326821171_simulate_smoke` | 最终代码快速检查及 CLI 恢复 | 18 个模拟重复、90 方法尝试；已验证恢复不改动完成记录 |

完整演示运行包含当时源代码 ZIP 和 R 引擎快照；运行后的 Python 驱动及数据读取修改不改变模拟统计引擎。已核验其 R 快照与当前 `src/epistat/r/engine.R` SHA-256 一致。原先各次开发运行移入 `.development-runs/`，包括第一次完整演示作为复跑比较对象；不删除历史记录，不将被修正的旧 NHANES 计数用作交付结果。

初始 Git 仓库尚无提交，运行的 `git_commit` 为 `null`；已保存的代码 SHA-256、源码 ZIP、R 引擎和配置快照用于本次追溯。

复现证据：[reproducibility.json](../studies/survey_missingness/reports/reproducibility.json)。正常化后的两轮结果 SHA-256 均为 `7df47273c70ba308a066f774173dbf51c4e55ec70bc8b4efaa7c9969d723a590`。可重新核对：

```powershell
.\.venv\Scripts\python.exe scripts/verify_delivery.py --first .development-runs/20261007T194543667514_simulate_demo --second studies/survey_missingness/runs/20261007T195251704571_simulate_demo --smoke studies/survey_missingness/runs/20261007T200326821171_simulate_smoke --output studies/survey_missingness/reports/reproducibility.json
```

以上示例中的历史验收结果仍以当时的留存记录为准。当前核对脚本的 `--smoke` 只检查已完成运行，不执行恢复，也不更改该次运行。通过 `--smoke` 预检必须有完整的执行凭据且配置一致。仅比较两份历史模拟时，允许按第一版格式读取当时没有执行凭据的记录。报告中 `receipt_present` 分别列出两份记录是否有执行凭据。只要任一份缺失，`execution_receipts_checked` 就为假。这种比较只能说明留存的数值是否一致，不补发凭据，不能证明当时确实独立执行过。新的比较报告区分 JSON 类型和方法失败数，指纹只在同一比较规则下核对。详细边界见[复现核对和工具位置](isolation.md)。开发存档及逐次 checkpoint 不进入 Git；在另一台电脑可自行新建两次相同配置的完整运行再比较。

诊断另在只读子进程中实际验证正常环境（返回 0）、禁用 site-packages 后的 Python 依赖缺失（返回 1）及不存在的 Rscript 路径（返回 1），无系统设置修改。记录见 [doctor_validation.json](../studies/survey_missingness/reports/doctor_validation.json)。每场景共用相同总体/抽样随机数，因此 600 个场景重复对应 100 个不同的总体与抽样实现，而非 600 个独立总体。

## NHANES 核对

最终审计来自 [nhanes_audit.json](../studies/survey_missingness/runs/20261007T195925714640_analyze_public/nhanes_audit.json)：

| 指标 | 数量 |
| --- | ---: |
| DEMO 总记录 | 9,971 |
| 仅访谈且原始 MEC 权重为零 | 427 |
| 检查且 MEC 权重为正 | 9,544 |
| 年龄 ≥20 的检查样本 | 5,474 |
| 成年人 BMI 缺失 / SBP 缺失 | 68 / 159 |
| BMI 与 SBP 同时观测 | 5,263 |
| 成年人且 SBP 有观测的分析域 | 5,315 |

当前 pandas XPORT 读取器曾将零权重读成极小正数。生产读取现用 `pyreadstat/ReadStat`，另显式筛选 `RIDSTATR=2`；原始文件未修改。测试保存已知零值及真实记录夹具，并用 R haven 逐行核对 BMI、SBP、年龄、权重和缺失位置。haven 与 pyreadstat 共用 ReadStat，因此这一部分是跨语言工作流核对，而非两个独立解析算法；独立统计方差参考另行实现。详见 [统计验证](statistical_validation.md)。

## 文献与创新的边界

检索截至 2026-10-07，最近三年及最近十二个月两个查询都受到每查询 15 条返回上限影响，日志明确 `truncated=true`。这是一轮聚焦探索，不能据此宣布检索完整或创新已经成立。经典模拟文献的题名查询无命中，已通过预设 PMID 补入。

本次 19 篇 PMC XML 实际下载成功，3 次全文请求未得到文章 body，错误已记录。全文下载、已阅读和具体论断支持分开保存；候选方案使用的若干重要来源仅核对摘要或局部方法，后续仍需完整评读。

推荐方向为设计信息插补在低自由度、稀疏整群和权重不均衡下的区间可靠性边界。当前实现验证的是基线实验；QR 满秩基底处理、加入抽样变量和 delta 调整本身都有既有方法背景，不作为新方法贡献。正式配置每场景 2,000 次仅已保存，未执行；候选方案提出的扩展因素与方法也未自动视为已实现。

下一阶段需要完成更全面查新、研究问题专属因素配置与敏感性分析，再依据实际实验写方法、结果和讨论。尚无完整论文、期刊投稿或 SCI 录用声明。
