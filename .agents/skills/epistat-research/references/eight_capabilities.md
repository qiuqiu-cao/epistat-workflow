# 研究能力入口

`config/research_capabilities.json` 将已有八项与新增三项研究能力映射到已有研究阶段。
当前 Codex 执行研究与判断；固定 GitHub 技能提供方法、模板和本地检查工具。
每项任务仍选择一个主用方法，只有明确缺口才读取辅助材料。

| 能力 ID | 能力 | 原有阶段 | 补充条件 |
|---|---|---|---|
| literature-search | 文献检索 | literature | citation-api-audit |
| literature-summary | 文献总结 | literature | critical-appraisal |
| protocol-design | 方案设计 | protocol | 无默认补充 |
| code-generation | 代码生成 | experiment | notebook-audit |
| experiment-execution | 实验执行 | experiment | 无默认补充 |
| result-analysis | 结果分析 | experiment | data-quality |
| writing | 写作 | writing | 无默认补充 |
| formatting | 排版 | writing | citation-formatting |
| idea-development | 选题发展 | idea | 无默认补充 |
| innovation-audit | 创新核验 | idea | 无默认补充 |
| paper-quality | 论文质量 | review | 无默认补充 |

```powershell
.\.venv\Scripts\python.exe scripts\research_capabilities.py list
.\.venv\Scripts\python.exe scripts\research_capabilities.py route --capability result-analysis --study survey_missingness
```

选择辅助资料后仍需读取必要原文，并记录读源、输入输出 SHA-256、实际操作与证据缺口。
不能把八个计划包、技能下载或检查器退出码当作八项研究任务已经完成。

## 工具作用与边界

- 文献检索：`python -m epistat.pubmed_batch` 保存公开 PubMed 搜索分页和 EFetch 原始响应，核对总命中、用户截断、重复与缺失。10000 命中窗口之外需细分查询；仅本进程限速。检索状态不提升全文阅读或论断支持。
- 文献总结：critical-thinking 帮助比较设计、偏倚和不确定性，输出注明实际阅读位置。GRADE/ROB 等体系需判断适用性，不能直接套到抽样方法模拟。
- 方案设计与实验执行：沿用既有实验设计、ARIS 审计及 Python/R 工具；调查设计、有限总体真值、MI 合并和 formal 审核保持项目规则。
- 代码生成：OpenAI Notebook 模板生成可重放的演示运行审计。当前适配器执行自己生成的 Python cells；未测试 Jupyter kernel/UI，也不替代 R 统计推断。
- 结果分析：EDA 本地脚本描述显式 CSV 的字段、缺失、重复等，默认有界；无权描述不能替代 survey 推断，也不能识别 MAR。
- 写作：已有一致性、引用和论断检查器只检查登记内容，仍要和实际结果、文献原文逐项绑定。
- 排版：Pandoc 3.12 与固定 CSL 在项目内运行，支持 Vancouver/NLM、APA、GB/T 7714 数字样式。仍需核对期刊例外；正文 Word/PPT 使用原有内容审核和逐页视觉验收。

完整来源、许可证、安装恢复、实例与限制见 `docs/github_skills_tools.md`。

新增三项的贡献卡、反证和逐项证据规则见 [research_quality.md](research_quality.md)。模板只是未填写架构，结构检查不执行研究、不评定创新或论文通过。
