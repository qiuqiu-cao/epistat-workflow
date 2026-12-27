# 从研究问题到可复现论文

本项目供个人开展流行病与卫生统计学研究。Codex 负责研究、核实、复核、整理写作证据和审查回稿，用户自行使用 Gemini 撰写和改写论文。Python 管理公开数据、配置和运行记录，R 执行统计推断。默认新建独立通用课题，按问题设计和验证分析。下列显式模拟示例才使用连续结局回归投影，修改目标参数须同步修改分析和验证。

## 日常命令

在项目根目录的PowerShell中执行。命令输出的`REPORT=`是本次生成的HTML报告路径。

```powershell
.\.venv\Scripts\python.exe -m epistat doctor
.\.venv\Scripts\python.exe -m epistat new-study my_next_study
.\.venv\Scripts\python.exe -m epistat literature my_next_study --query "<本题公开检索式>" --as-of YYYY-MM-DD --limit 20
# 以下为已有复杂抽样演示。要新建同类演示时用 new-study <id> --kind simulation
.\.venv\Scripts\python.exe -m epistat simulate survey_missingness --profile smoke
.\.venv\Scripts\python.exe -m epistat simulate survey_missingness --profile demo
.\.venv\Scripts\python.exe -m epistat analyze survey_missingness
```

`simulate`在一个命令内完成总体生成、抽样、缺失处理、分析和报告。`analyze`在一个命令内完成NHANES公开文件读取/下载、审计、分析和报告。`literature --fulltext`尝试获取允许访问的PMC XML全文，获取失败写日志；下载全文不会自动设置“已读”或“论断支持”。研究名使用小写ASCII字母开头，后接小写字母、数字、下划线或短横线，最长64字符；已有目录不会覆盖。

已有模拟任务的恢复和报告重建按实际运行ID执行：

```powershell
$taskRun = '替换为studies下runs目录中的运行ID'
.\.venv\Scripts\python.exe -m epistat simulate survey_missingness --profile demo --resume $taskRun
.\.venv\Scripts\python.exe -m epistat report survey_missingness --run $taskRun
```

恢复必须保持原配置、代码、依赖与输入指纹一致；变化时创建新运行。成功的重复通过检查点继续，损坏检查点保留为诊断文件并重算。统计核心修改后重新运行相关测试和独立R参考核对，不能将旧检查点与新实现混为同一批结果。

## 研究档案及证据状态

每项研究包含配置、方案、文献、原始/处理数据、运行目录和稿件。共用实现放在`src/epistat/`。运行的`manifest.json`、配置快照、源代码快照、日志与结果文件共同构成可追溯档案；文档的修订和方案审核另外保存在`protocol/`。原始公开文件保持原始字节，不能覆盖或将下载失败替换为模拟数据。

| 信息 | 最低可追溯依据 |
|---|---|
| 原始数据 | 下载URL、时间、SHA-256、真实格式和官方变量字典 |
| 模拟数值 | 运行ID、配置和代码指纹、随机种子、逐次结果及汇总CSV |
| 文献身份 | DOI/PMID或官方目录，标题、作者、刊物、年份核对状态 |
| 论断支持 | 来源段落/表图/页码与该论断相符；不要只凭题名标记支持 |
| 候选创新 | 最近相关论文、具体差异、可检验贡献和尚待核实事项 |

文献四个状态分别管理：“元数据已核实”“全文可获取/已获取”“已阅读全文”“局部论断支持”。阅读部分内容应写明实际章节，并保持完整阅读状态为未完成。重要标记须由真实检查产生，人类已读不能由模型代为确认。重新检索更新元数据时保留人工审核列。

`manuscript/claim_evidence.csv`用于逐条关联论断与证据。数值论断填写`run_id`、`result_file`及`verification_status`；背景论断填写文献`source_id`并在文献审核矩阵补来源位置。没有运行结果时留空并写“待实验”，不能填入预期值。选择性汇报、删去失败方法、补造参考文献都不属于写作润色。

## 工作阶段和质量门槛

1. **初步研究框架。** 一句话写明研究问题、目标参数、数据条件与拟贡献。定向检索近三年和最近十二个月，并补经典方法；本项目已保存PubMed/Crossref检索记录。截断命中不是系统综述，新意尚须全文比较。
2. **实验方案。** 按ADEMP列目的、生成机制、目标参数、方法和指标。先明确真值、抽样概率、方差和自由度，再写模拟；预先设置失败定义与Monte Carlo精度。方法和软件选择要有对照依据。
3. **实验与审计。** 使用`smoke`检查流程，再用`demo`演示。检查数据合并、设计结构、插补日志、矩阵秩、拟合失败及重复运行。修改统计核心要完成单元测试和独立R参考核对。
4. **方法与结果。** 先描述实际实施的方案，再从CSV/JSON生成表图和结果文字。保留失败分母、模拟误差和解释边界；实施偏离要记录为方案修订。
5. **讨论。** 结合最近文献解释适用条件、失效边界和可迁移性。模拟优势不能证明真实数据MAR、因果效应或临床部署价值。
6. **重写引言与摘要。** 用已经验证的研究问题、贡献和结果重建叙述；期刊格式、引用、伦理、数据可用性与AI披露在投稿前单独核对。正式发布、投稿或联系他人不是此工作流的自动动作。

阶段性检查用于发现缺失证据和统计问题；用户已授权的公开下载、例行修复与样例实验可以继续完成。正式研究应在锁定研究方案与通过方法审核后执行，而不是把`formal`配置名称当作研究成熟证明。第一阶段交付工作流与研究方案。医学论文由用户用 Gemini 撰写，GPT 负责科研、证据整理与回稿核查。

## 首例的入口与边界

- [三个候选研究问题](../studies/survey_missingness/protocol/candidate_questions.md)给出可行性排序和已有工作重叠。
- [英文研究方案](../studies/survey_missingness/protocol/research_protocol_en.md)与[中文说明](../studies/survey_missingness/protocol/research_protocol_zh.md)规定当前演示及尚未实现的正式扩展。
- [文献核实记录](../studies/survey_missingness/protocol/literature_verification.md)记录已检查部分，未声称完整阅读全文。
- [图表规范](figure_guidelines.md)约定分母、单位、不确定性与运行来源。

当前模拟真值是当次生成总体的回归投影系数。NHANES样例是20岁及以上且收缩压有观测的受检者BMI/SBP关联；没有真实覆盖率，也不作因果推断。MNAR敏感性研究和复杂抽样预测验证另列候选方向，不在首阶段冒称已经完成。
