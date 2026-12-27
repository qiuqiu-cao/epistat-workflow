# 本地证据检索与阶段交接

在第一阶段 Python 编排、R 推断和运行快照的基础上，第二阶段实现证据检索、阶段交接与正式方案审核。参考图中的五层是组织结构；实际已连接的能力与尚未连接的接口分别列出，避免把架构示意当作已经部署的系统。

## 五层的实际落地

| 层 | 本机实现 | 目前边界 |
| --- | --- | --- |
| 科研业务流程 | `workflow` 保存研究、方案、实验、方法结果、讨论、引言摘要的状态快照；`audit` 检查来源文件 | 文件存在不等于阶段已完成科学审查 |
| 执行角色 | 五个角色的输入、输出与质量边界保存在 `handoff.md` 和 `tasks.json` | 由当前会话按角色执行；未部署常驻自动调度 Agent |
| Skills 与工具 | academic-research-suite 的状态追踪与材料交接约定；项目 CLI 和独立 R 参考验证 | 用户研究约定优先；不自动跨阶段审批 |
| 工具接口 | Python→R 子进程、公开元数据与 NHANES 适配器；BibTeX/RIS 输出 | EndNote/Word/PPT 的专用 MCP 接口未连接；RIS 可人工导入文献软件 |
| 知识与资源 | 本地 SQLite 全文索引，元数据、摘要、PMC 正文、方案、论断表和完成运行的说明 | 使用词项检索；没有向量模型、外部生成模型或自动全文问答 |

新增能力使用现有 `.venv` 和 Python 标准库；SQLite FTS5 的 `MATCH` 与排序依据见 [SQLite 官方文档](https://www.sqlite.org/fts5.html)。检索是为后续阅读提供片段和位置，不能将排名当作论断证据强度。

## 日常闭环

```powershell
# 每轮资料变动后建立新索引；旧版本保留
.\.venv\Scripts\python.exe -m epistat index survey_missingness

# 先查片段，再核对完整上下文；用 source_id 限定一篇文献
.\.venv\Scripts\python.exe -m epistat search survey_missingness 'Monte Carlo uncertainty' --limit 3
.\.venv\Scripts\python.exe -m epistat search survey_missingness 'imputation' --source PMID30652356 --limit 3

# 导出阶段交接和机器审计
.\.venv\Scripts\python.exe -m epistat workflow survey_missingness
.\.venv\Scripts\python.exe -m epistat audit survey_missingness
```

索引与状态均只使用当前研究目录。原始受试者数据不进入全文索引；私有稿件不会发送到外部服务。当前支持元数据 JSON、PMC XML、Markdown 与论断 CSV；PDF、Word、图片及 CAJ 的正文导入未实现，不将其列为已经解析的内容。

`knowledge/builds/<版本>/` 保存数据库和清单；`knowledge/latest.json` 指向最新可用索引。检索显示来源文件、原始 SHA-256、DOI/PMID、章节或行号、元数据核实、阅读全文和局部支持状态。资料增删修改、审核矩阵变化或索引文件损坏时，旧索引失效，应重新 `index`。解析失败写入清单；不静默用摘要替代失败的全文并称为全文检索成功。

`workflow/snapshots/<版本>/` 保存 `status.json`、`dashboard.html`、`handoff.md`、`tasks.json` 和校验清单，`workflow/latest.json` 仅更新当前版本指针。每次输出都是该时间点的快照，后续修改不覆盖历史快照。材料护照默认 `UNVERIFIED`：机器检查通过仅说明所列文件与指纹一致、来源指针可定位，不说明正文中的所有数字或科学解释已核实。

`audit` 发现损坏/缺失的已记录报告、原始文件、运行快照或失效的来源指针时返回 1，并在新快照列出问题。研究尚未查新、未完成正式方案、尚无稿件等状态单独保留。数值论断的文字与 CSV 单元格是否一致仍需实质核对；审核声明不会被“文件存在”自动升级。

新报告额外保存源结果、检查点及运行材料的哈希；审计将输出完整性与源输入新鲜度分别列出。旧报告没有记录源输入时显示 `not_recorded`，保留原始报告，不把输出哈希当作已验证源结果一致性。损坏运行快照会阻止恢复；缺少保存的 R 引擎时不会自动改用当前引擎。

## 正式研究审核

```powershell
.\.venv\Scripts\python.exe -m epistat plan-review survey_missingness
```

该命令仅创建 `protocol/formal_plan.yaml` 的待填模板（已有文件不覆盖）以及新的 `protocol/reviews/<审核ID>/review.json` 和签名快照。首先实质填写研究问题、ADEMP、失败处理、Monte Carlo 精度、敏感性分析和实现范围，再生成新的审核记录。模板不是研究方案已经获批的证明。

审核者应确认配置与实现一致、方法和独立统计参考已经核对、未解决问题已处理，再填写真实的 `reviewer`、`reviewed_at`、`decision` 与检查字段。科学判断由实际审核者作出；软件只能检查记录结构与锁定文件。审核绑定配置、源码、依赖锁文件、方案及验证证据；相关文件改变后，重新生成并审核新版本。

通过实质审核后按实际 ID 运行：

```powershell
.\.venv\Scripts\python.exe -m epistat simulate survey_missingness --profile formal --review <审核ID>
```

缺少审核、待审、拒绝、字段不全、未解决问题或指纹失配会在 R 启动前拒绝执行。`formal` 需要明确正式研究用途；现有配置中的演示用途必须在完成方案后相应修订。运行仍保留失败分母、设计方差与 Monte Carlo 误差。方案审批不代替对正式结果的诊断、解释和稿件审查。

## 后续接入顺序

完成关键文献全文比较及研究问题专属因素实现，审核并运行正式实验，然后依次生成方法与结果、讨论、引言与摘要。需要 Word/EndNote/PPT 时，先按具体输出需求接入相应工具；当前阶段不为了图中的每个方框安装软件或声称已有接口。

状态与交接借鉴 [academic-research-suite](C:/Users/Administrator/.codex/skills/academic-research-skills/SKILL.md) 的材料护照和状态追踪。本实现是遵循本项目研究约定的本地适配，不声称通过完整 ARS 上游模式或全部 schema 校验。
