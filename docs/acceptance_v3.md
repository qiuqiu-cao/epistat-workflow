# 五层科研闭环验收记录

2026-10-08，本轮工程与演示验收完成。当前 Codex 调度五角色，统计实验由原有 Python/R 环境执行，知识检索和文档组件独立运行。正式研究方案审核仍为 `pending`，候选创新仍为 `UNVERIFIED`；本次验收不提升这些科学状态。

## 已验收产物

最终版本为 `2026-10-08T013539_0800-c9329a7d`。

| 产物 | 检查结果 |
| --- | --- |
| [英文 Word 研究方案与演示报告](../studies/survey_missingness/exports/2026-10-08T013539_0800-c9329a7d/output/research_report.docx) | 5 页，正文与表格可编辑，全部页面逐页查看 |
| [中文研究汇报 PPT](../studies/survey_missingness/exports/2026-10-08T013539_0800-c9329a7d/output/research_brief.pptx) | 16:9，8 页，全部页面逐页查看 |
| [实际引用 RIS](../studies/survey_missingness/exports/2026-10-08T013539_0800-c9329a7d/output/cited_references.ris) | 6 篇，与 Vancouver 正文引用一致 |
| [完整研究 RIS](../studies/survey_missingness/exports/2026-10-08T013539_0800-c9329a7d/output/study_references.ris) | 37 篇，保留研究文献库 |

报告的 87 个结果数字绑定 18 个输入文件及其运行、字段和原值。最终 [导出记录](../studies/survey_missingness/exports/2026-10-08T013539_0800-c9329a7d/export_record.json) 为 `accepted`，含产物 SHA、工具版本及代码校验值、引用映射和 13 张页面图的实际独立审查记录。渲染图用于检查，不是论文交付附件。

## 实际闭环

[持久账本](../studies/survey_missingness/workflow/tasks/ledger.json) 中，文献、方案、实验、写作、质量控制五角色均为 `accepted`。原生工作者实际写入独立 attempt 目录，提交后由不同身份审查，协调者核对目标文件指纹并提升规范产物。

写作发生两轮实际返修。第一轮补充均值插补的不确定性边界、CDC 测量与设计来源、Monte Carlo 误差单位及缩写说明。第二轮由逐页质量审查返回写作任务，去除造成大段留白的分页提示；生成器同时修复继承的标题装饰线、空白分页和表头断词。第二轮科学内容除分页提示外与此前批准稿完全一致。旧稿、首次未通过的视觉检查、影响范围和下游失效事件均保留。

当前质量控制 [验收报告](../studies/survey_missingness/workflow/deliverables/independent_quality.md) 和 [独立检查证据](../tests/evidence/workbench_v3/) 保留具体依据。任务通过不替代 `plan-review`，也不把局部阅读升级为阅读全文。

## 验证结果

| 检查 | 实测结果 |
| --- | --- |
| 全套测试 | 469 项通过，含原有 324 项及新增 145 项；[原始输出](../tests/evidence/workbench_v3_pytest_result.txt) |
| `doctor --all` | 统计、中文路径、知识模型、Word、PPT 和渲染器均为 `ready`；[诊断记录](../tests/evidence/workbench_v3/doctor_all.json) |
| 工作流机器审计 | `pass`，问题列表为空；[最终快照](../tests/evidence/workbench_v3/final_workflow_status.json) |
| 新快速模拟 | `20261008T003314193367_simulate_smoke` 完成，18 个场景检查点、90 次方法记录，与历史快速检查的十项核心数值一致，绝对容差 `1e-12` |
| 独立 R 核对 | 正规方程、PSU score 方差、插补合并与有限自由度区间重新核对；该检查共享 `mice` 插补抽样，不声称是独立插补算法 |
| 共享库 | 35 篇 DOI/PMID 去重元数据；公开原件和 43 个公共片段向量可复用，不共享研究阅读或支持状态 |
| 离线混合检索 | 1,597 × 384 的 float32 归一化矩阵，分块最多 384 tokens，中英文及来源筛选通过；[实测证据](../tests/evidence/workbench_v3/knowledge_validation.json) |
| 文档定位 | PDF 记录页码；DOCX 记录标题、段落及表格位置；扫描与加密情况保留缺口，无 OCR |
| 内容与视觉 | 结果数字、引用、输入与产物 SHA 一致；最终五页 Word 和八页 PPT 全部独立逐页检查通过 |

新增测试覆盖依赖、并发提交、目标冲突、两轮返修上限、中断恢复、下游失效、正式协议签名边界、来源别名、研究隔离、不可覆盖原件、文档位置、受试者原始数据排除、离线模型、损坏向量和旧关键词索引兼容。具体记录及本轮源文件校验值见 [机器验收清单](../tests/evidence/workbench_v3/validation.json)。

## 使用与边界

命令与恢复步骤见 [五层工作流说明](workbench_v3.md)，内容清单见 [导出规范](export_manifest.md)。现有统计依赖锁定保留，知识环境使用 `.venv-knowledge/`，固定 E5 提交 `614241f622f53c4eeff9890bdc4f31cfecc418b3`。准备阶段下载模型；索引与查询只读本地模型。文档使用 Codex 内置依赖和项目内 LibreOffice Portable，不安装系统 Office、不增加模型 API 或常驻服务。

本轮使用历史演示结果、真实 NHANES 样例及新快速检查，没有运行正式大规模实验。正式方案的十个实质字段仍需补齐，最近文献检索的截断与阅读全文缺口仍保留。NHANES 结果是观测关联，不计算未知真值的覆盖率，不作因果解释。DOCX/PPTX 已经渲染检查，未额外在原生 Microsoft Office 应用中检查兼容性。

一个字节相同的备用 LibreOffice 下载包因自动审批策略阻止删除而保留；主渲染器、模型与项目功能不受影响。
