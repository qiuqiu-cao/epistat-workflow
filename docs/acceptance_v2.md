# 第二阶段验收记录

验收日期：2026-10-07，Asia/Shanghai。本阶段交付本地证据检索、阶段交接、正式方案审核门槛及来源完整性修复。统计模型、正式研究问题扩展与创新判断未由本次工程验收代为完成。

## 可打开的结果

- [工作流状态面板](../studies/survey_missingness/workflow/snapshots/20261007T205643521371/dashboard.html)、[阶段交接](../studies/survey_missingness/workflow/snapshots/20261007T205643521371/handoff.md)、[完整状态 JSON](../studies/survey_missingness/workflow/snapshots/20261007T205643521371/status.json)。
- [实际 CLI 验证记录](../studies/survey_missingness/reports/workflow_validation/20261007T205628194158/validation.json)：保存各命令、返回码、标准输出、检索结果、运行与文件指纹。
- [索引构建清单](../studies/survey_missingness/knowledge/builds/20261007T205642586698CST_cd59917307c5/manifest.json)。
- [新快速实验](../studies/survey_missingness/runs/20261007T205633058012_simulate_smoke/report/report.html)、[源输入与输出校验清单](../studies/survey_missingness/runs/20261007T205633058012_simulate_smoke/report/artifact_manifest.json)。
- [待审方案模板](../studies/survey_missingness/protocol/formal_plan.yaml)、[待审记录](../studies/survey_missingness/protocol/reviews/20261007T205628287045_formal_c95482ae9270/review.json)。

## 实际验证

| 项目 | 结果与依据 |
| --- | --- |
| 测试 | `206 passed in 8.33s`；[实际测试摘要](../tests/evidence/workbench_pytest_result.txt)，包含独立 R 统计参考核对 |
| 本地索引 | 38 个输入文件、54 个来源标识、1,346 个片段、0 个解析错误；来源标识包含文献、方案、运行和论断，并非 54 篇论文 |
| 文献状态 | 状态快照包含 37 条文献、19 份本地全文；完整阅读状态仍为 0，检索未改变人工阅读与论断支持文件 |
| 检索 | `Monte Carlo`、`缺失`、限定 `PMID30652356` 的 `imputation` 均有命中；返回位置与实际原文件 SHA-256 一致 |
| 快速实验 | `20261007T205633058012_simulate_smoke`：18 个场景重复、90 次方法尝试、0 个方法失败，仍为演示 |
| 恢复 | 同一新运行的 CLI 恢复返回 0，全部 18 个检查点 SHA-256 未变 |
| 正式运行前检查 | 缺少审核与指定待审记录两种命令均返回 1；拒绝发生在新建正式运行前，未创建正式实验 |
| 文件与来源审计 | 严格 `audit` 返回 0；新报告输出校验与底层结果新鲜度均通过 |
| 异常边界 | 测试验证输入增删修改、索引失败、研究隔离、目录链接逃逸、损坏资料快照、跨运行结果误引用、输出与底层结果不一致、快照损坏后恢复拒绝 |

验证复跑命令为 `.\.venv\Scripts\python.exe scripts/validate_workbench.py survey_missingness`。该命令会创建新的待审记录、快速实验、索引和状态快照；不会替代正式研究审核。完整检索结果和检查点校验值见实际 CLI 验证 JSON。

## 修复与解释边界

恢复前及执行前核对 R 引擎和源码 ZIP；缺失引擎不再回退到当前实现。新报告记录底层结果、检查点、配置和运行材料的哈希，审计可以识别报告与源结果不一致。损坏文献或原始数据清单进入失败状态快照；正式方案审核绑定代码、配置、方案、依赖及统计验证证据，批准记录还检查实际安装环境。

旧运行、旧报告和第一阶段验收材料保持历史来源。三个第一阶段报告只有输出哈希，故新鲜度显示 `not_recorded`；新审计不会把它们升级为已经检查过底层结果的报告。当前源码指纹已变，旧运行不能用新代码恢复。机器文件审计通过不代表论断语义、创新或正式研究已获科学批准。

当前能力是本地词项检索与角色交接，未部署向量模型、常驻自主 Agent 或 EndNote/Word/PPT 的专用 MCP 接口。下一步科学工作是完善正式方案、查新和研究问题专属实验；[操作说明](workbench_v2.md)列出具体流程。
