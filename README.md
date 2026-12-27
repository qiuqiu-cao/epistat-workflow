# EpiStat · 流行病与卫生统计学研究工作流

个人科研工作流私有备份。Python 编排，R 统计推断，按课题独立管理选题、检索、原始证据、研究设计、干实验、独立复算、制图和回稿核查。正文写作及改写由用户自行完成。

[项目约定](AGENTS.md) · [日常操作](docs/daily_workflow.md) · [科研判断](docs/inquiry.md) · [研究技能](.agents/skills/epistat-research/SKILL.md) · [课题隔离](docs/isolation.md) · [干实验](docs/dry_experiments.md) · [回稿审查](docs/paper_evidence.md)

## 在 Windows 恢复

推荐 Python 3.13 与 R 4.4.1，确保 Rscript 可用或设置 EPISTAT_RSCRIPT。首次恢复需要访问软件包源。以下命令从仓库根目录执行。

```powershell
py -3.13 scripts/bootstrap.py --restore
.\.venv\Scripts\python.exe -X utf8 scripts/health_current.py
.\.venv\Scripts\python.exe -X utf8 scripts/research_skills.py doctor --deep
.\scripts\run.cmd status
```

新会话可直接说“新建独立研究，方向为……。先检索最接近的先例，提出可推翻的预测，再按探索性研究推进。”正式研究另需独立审核和 formal 配置。工作包、项目测试及旧验证材料不授予批准。

## 备份范围

- 保留统计源码、测试、项目技能、固定版本方法库、模板、文档、依赖锁和原始许可。项目配置已去除旧课题的存储清理和护栏例外。默认忽略未跟踪文件，新增共享文件需逐项检查后显式加入。
- 不含个人课题、论文、受试者研究数据、完整任务账本、私有文库、密钥、已安装环境及模型。测试目录中的微型 [CDC 公开格式样例](tests/fixtures/README.md) 只供读取回归。保留少量统计软件验证记录，仅代表原环境。
- [方法来源](docs/research_skills.md) 许可各异，部分仅供非商业用途或未明确再分发许可。保持私有。未收录仅供本机使用的第三方 PPT 编辑器镜像及 WASM。相关预览与导出功能在此副本中不完整。
- 离线语义检索和文档工具按需查看 scripts/setup_knowledge.py 与 scripts/setup_tools.py 的 --help，在新设备重新配置。治理工具 ruff 与 mypy 使用独立 .venv-dev。
- 文档中涉及旧研究或历史任务的路径仅供原机查档。完整的历史复验需要原件，尤其是旧书目、审核门槛和顺序敏感性练习。不要以空文件或模拟审批替代。

## 可选的公开统计基准

[基准程序](workflow/tasks/subpopulation-analysis-blind-lab/prepare.py) 按原始文件指纹检查 CDC NHANES 2015–2016 的 [DEMO_I](https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2015/DataFiles/DEMO_I.xpt) 与 [BMX_I](https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2015/DataFiles/BMX_I.xpt)。需要重放时，在干净克隆的 studies/survey_missingness/data/raw 下放置这两份公开文件并保留原文件名。仅在首次生成、输出 CSV 尚不存在时运行下列命令。

```powershell
$lab = "workflow/tasks/subpopulation-analysis-blind-lab"
.\.venv\Scripts\python.exe "$lab/prepare.py" "$lab/materials"
```

仓库仅保存该基准的设计、程序、参考值和校验依据。基准目录内 current.json 仅摘录冻结参考指纹，不包含原运行和审核账本。
