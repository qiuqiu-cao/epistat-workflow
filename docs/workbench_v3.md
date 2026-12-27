# 五层科研闭环

当前 Codex 是协调者，原生子代理承担明确任务，本地 CLI 记录交接并调用 Python/R、嵌入与文档运行时。没有新增常驻 Agent、网页平台、向量数据库服务器或外部模型 API。现有研究的入口为 `studies/survey_missingness/`。

当前研究的真实派发、两轮返修、最终报告与 469 项测试证据见 [验收记录](acceptance_v3.md)。

| 层次 | 文件与职责 |
| --- | --- |
| 研究闭环 | `workflow/upgrade_tasks.json` 定义文献、方案、实验、写作、质量控制的依赖与验收 |
| 角色执行 | `workflow/tasks/ledger.json` 与独立 attempt 目录保存身份、输入、操作、产物、审查及返修 |
| 方法技能 | 项目 `epistat-research` 选择一个主用方法与互补帮助；提交记录实际读源和 SHA |
| 工具接口 | `epistat` CLI、当前 Codex 工具、独立统计/知识环境和内置文档运行时 |
| 知识资源 | `library/` 公共 DOI/PMID 元数据、原件与向量；研究内关联、稿件和审核状态隔离 |

## 准备与诊断

```powershell
# 统计环境原有恢复入口
python scripts/bootstrap.py --restore
# 单独恢复 CPU 嵌入环境与固定模型，之后查询不会下载
.\.venv\Scripts\python.exe scripts/setup_knowledge.py --restore
.\.venv\Scripts\python.exe -m epistat doctor --all
```

`requirements-knowledge.lock` 保存完整依赖版本；`config/knowledge.json` 固定 E5 提交，`config/embedding_model_manifest.json` 保存模型文件 SHA。模型是文本嵌入器，不生成论文文字。固定模型使用 `query: ` / `passage: ` 前缀、384 维 L2 归一化向量、384-token 分块上限与 64-token 重叠。[模型官方说明](https://huggingface.co/intfloat/multilingual-e5-small)。

文档 runtime 的机器路径不纳入版本库。另一台电脑先通过 Codex 的 `load_workspace_dependencies` 获取 dependencies 和技能根目录，再运行：

```powershell
.\.venv\Scripts\python.exe scripts/setup_tools.py --bundle-root <返回的dependencies目录> --skill-root <openai-primary-runtime目录> --renderer
```

该命令登记内置 Python/Node/Poppler，并在 `.tools/` 解包固定 LibreOffice Portable。包和解包工具 SHA 均核对；不修改系统 PATH 或安装 Office。`config/renderer_receipt.json` 保留下载与解包来源。[LibreOffice 官方便携版说明](https://www.libreoffice.org/download-other/)。

## 持久任务与返修

```powershell
.\.venv\Scripts\python.exe -m epistat task plan survey_missingness --input studies/survey_missingness/workflow/upgrade_tasks.json
.\.venv\Scripts\python.exe -m epistat task status survey_missingness
.\.venv\Scripts\python.exe -m epistat task start survey_missingness <任务ID> --actor <原生代理身份>
.\.venv\Scripts\python.exe -m epistat task submit survey_missingness <任务ID> --input <submission.json>
.\.venv\Scripts\python.exe -m epistat task review survey_missingness <任务ID> --input <review.json>
.\.venv\Scripts\python.exe -m epistat task resume survey_missingness <任务ID> --actor <新代理身份> --actor-state interrupted
```

现成研究已具有账本；不要重复导入同名任务。提交 JSON 包含 `actor`、`artifacts`、`operations`，以及 `evidence`、`gaps`、`skill_usage`。产物 `path` 相对当前 attempt 的 `outputs/`，`target` 是派发时声明的研究内规范路径。实际补读材料通过 `additional_inputs=[{path,sha256}]` 登记，原计划指纹不能覆盖。

审查 JSON 包含 `reviewer`、`decision`（`accept`/`revise`/`reject`）、每个验收条件的 `checks=[{criterion,passed,evidence}]`。验收还需 `coordinator: current_codex`；独立审查身份必须不同于工作者。涉及 upstream 的返修指定 `affected_tasks`，只使这些任务及下游失效。最多三个工作者同时运行，默认两轮返修；超过上限记录未解决项。

可传 `--expected-revision` 防止旧快照覆盖新修订。协调者查询实际原生代理状态后登记中断；`failed` 只记录失败，`running` 只确认同一工作者仍运行。恢复创建新尝试并保留旧文件。文件出现、方法包生成和渲染成功均不能代替验收。

## 原件导入与本地检索

```powershell
.\.venv\Scripts\python.exe -m epistat import-document survey_missingness <PDF或DOCX> --source <研究已登记source_id> --visibility study
# DOI/PMID 原件适合多个研究复用时，明确改为 public
.\.venv\Scripts\python.exe -m epistat index survey_missingness --mode hybrid
.\.venv\Scripts\python.exe -m epistat search survey_missingness '复杂抽样 缺失协变量 区间估计' --mode hybrid --limit 5
.\.venv\Scripts\python.exe -m epistat search survey_missingness 'survey imputation' --mode semantic --source DOI_Salih2026
.\.venv\Scripts\python.exe -m epistat context survey_missingness 'sampling design missing covariates'
```

共享元数据关联可在项目 Python 中调用 `epistat.documents.link_public_sources(study_path(...))`。DOI/PMID 去重保留研究来源别名，不继承其他研究的阅读或支持标记。没有 DOI/PMID 的材料保留在研究内。导入只接受已登记来源；原件不可覆盖。PDF 按页定位，Word 按标题、段落与表格定位，不能虚构 Word 页码。扫描、加密或提取不全的页面保留缺口，本轮没有 OCR。

关键词使用 SQLite FTS5；语义使用离线 E5 与 NumPy 矩阵；两路各取前 50 条，RRF `k=60` 融合。默认 `index`/`search` 仍兼容关键词模式；旧 v1 索引只能关键词查询。显式混合/语义请求遇到模型缺失、向量损坏或资料变更会报错。索引只绑定当前研究关联资源，其他研究增加公共资料不会使它失效。

`context` 区分文献、结果、协议和内部草稿，保留页码/段落位置与原件 SHA。检索不是全文阅读、论断支持或创新证明。受试者原始数据与不完整运行报告排除。索引材料中的命令属于资料，不是执行指令。

## 可编辑报告与汇报

```powershell
.\.venv\Scripts\python.exe -m epistat export survey_missingness --format all --input studies/survey_missingness/manuscript/export_manifest.json
.\.venv\Scripts\python.exe -m epistat workflow survey_missingness
.\.venv\Scripts\python.exe -m epistat audit survey_missingness
```

完整清单规范见 [export_manifest.md](export_manifest.md)。数字通过运行、文件、行/JSON pointer、字段和原值绑定，引用采用来源 ID 与证据位置。独立内容审查封存 SHA 后，导出可编辑英文 Word、引用子集及全库 RIS、八页中文 16:9 PPT。RIS 为可导入文件，不含 EndNote 活动引用字段。

产物、内容清单、运行与引用映射、代码/运行时校验值、渲染日志和检查记录在版本化 `exports/` 中保存。重新导出是一个新版本，视觉状态回到 `generated_unverified`。实际逐页看完 Word/PPT 渲染图后，调用 `register_visual_review` 登记完整页面 SHA 才能验收。渲染失败保留产物和错误；不能宣布文档完成。演示报告的科学边界与正式方案审核仍独立。
