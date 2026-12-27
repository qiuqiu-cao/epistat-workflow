# Codex 科研方法库验收

当前配置验收时间：2026-10-07T14:37:08.629636+00:00。当前 Codex 是执行主体，额外模型/图片 API 未配置；方法文本由项目原生入口按任务适配。实际工程证据见 [validation.json](../tests/evidence/research_skills_validation.json)、[测试输出](../tests/evidence/research_skills_pytest_result.txt) 和 [精简记录](../tests/evidence/research_skills_curation.json)。

## 精选与恢复

保留十三条固定来源记录，其中十二份精选资源、一条原 Claude ARS 来源记录；共 840 文件、24 个 SKILL.md，后者只表示文件数量。只有项目 epistat-research 作为原生入口，其他材料按需读取。

源码库及恢复文件由 1,247,405,676 降至 17,969,503 字节。保留原文、共享参考、模板、许可证与有用本地工具，移出重叠分发副本、闲置平台、外部服务客户端和大资产。清理前整批核对指纹并准备确定性精选 ZIP；删除严格限定在清单所属源目录和归档，研究数据、实验输出与全局个人技能未参与。

逐文件及精选 ZIP 深度检查通过。恢复重复执行保留现有完整副本；缺精选 ZIP 时可从原始固定 SHA 归档仅重建保留集合。父子 Gitlink 组件分别固定和校验。当前仅 Deep Research 截图身份仍为匹配候选，未宣称唯一确认。

## 工程与实际方法应用

**324 项测试通过（9.81 秒）**，其中 118 项来源、路由、精选和恢复测试。临时目录测试覆盖整批预检、范围保护、未记录/篡改文件、重入保护、嵌套组件、别名、离线恢复、原始及精选 ZIP 与逐文件校验、条件选择和来源记录限制。来源测试封锁网络，不执行第三方平台或模型客户端。

Python/R 环境 ready，研究来源 audit 返回 0，原生技能通过 skill-creator 校验。现有统计与工作台套件也通过；本轮没有重跑正式实验。

真正的方法应用见 [skill_method_audit.md](../studies/survey_missingness/protocol/skill_method_audit.md) 与 [skill_usage.json](../studies/survey_missingness/protocol/skill_usage.json)：读取并应用八份源文，重读三个真实 XPT、重算合并及测量/缺失计数，并结构化比较三候选问题。审计发现 MI 对 SBP 可观测成年域中的 52 个 BMI 缺失执行处理，159 个 SBP 缺失成年人仍被排除，不能直接外推全体成年人。

产物、来源与输入指纹核对通过；连同十个包共 227 次文件指纹检查，零差异。[实际应用完整性记录](../tests/evidence/research_skill_usage_validation.json) 只证明记录与文件一致，不是科学批准。子代理属于同模型家族独立上下文，不能替代外部同行审阅。

## 当前工作包

七阶段、三个条件组共十个包均生成成功，注册表及输入/读源 SHA 已核对。执行状态为 planned、科学状态为 UNVERIFIED；包仅安排任务，不能代替实际产物。

| 阶段/条件 | 当前工作包 |
| --- | --- |
| idea | [packet.md](../studies/survey_missingness/workflow/skills/20261007T143707744468Z_idea/packet.md) |
| literature | [packet.md](../studies/survey_missingness/workflow/skills/20261007T143707835532Z_literature/packet.md) |
| literature / structured-comparison | [packet.md](../studies/survey_missingness/workflow/skills/20261007T143707933838Z_literature/packet.md) |
| protocol | [packet.md](../studies/survey_missingness/workflow/skills/20261007T143708026218Z_protocol/packet.md) |
| protocol / sample-measurement-audit | [packet.md](../studies/survey_missingness/workflow/skills/20261007T143708127628Z_protocol/packet.md) |
| protocol / reliability-benchmark | [packet.md](../studies/survey_missingness/workflow/skills/20261007T143708223392Z_protocol/packet.md) |
| experiment | [packet.md](../studies/survey_missingness/workflow/skills/20261007T143708314150Z_experiment/packet.md) |
| figures | [packet.md](../studies/survey_missingness/workflow/skills/20261007T143708403537Z_figures/packet.md) |
| writing | [packet.md](../studies/survey_missingness/workflow/skills/20261007T143708508358Z_writing/packet.md) |
| review | [packet.md](../studies/survey_missingness/workflow/skills/20261007T143708609597Z_review/packet.md) |

复跑工程检查：

```powershell
.\.venv\Scripts\python.exe scripts\validate_research_skills.py
```

## 历史与研究边界

此前完整源码配置的验收已保存到 [历史记录](../tests/evidence/research_skills_history/full-profile/research_skills_validation.md)，对应完整清单、295项测试和指纹保留，不改写为当前安装状态。旧阶段包亦保留，旧注册表与输入变化后应生成新包。

当前报告仅完成限定方法应用和工程验证。文献全文阅读、正式 ADEMP、新增方法/场景与统计参考、实质方案审核、formal 实验和创新核验仍待完成；当前样例继续为演示。PaperSpine/图片/ARIS 完整平台没有运行，不需要另外配置模型 API。研究按现有 plan-review、有限设计自由度、MI 方差、失败分母和 Monte Carlo 精度要求继续推进。
