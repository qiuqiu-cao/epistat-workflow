# 当前环境恢复与运行

历史验收是特定时间、输入和工具下的记录，并非当前可复现性的保证。原候选的科学门槛为 `NOT_ESTABLISHED`，四项释放条件不满足，正式实验保持关闭。`health_current.py` 只检查部分锁定包、技能快照及已发现证据缺失；它不验证所有 R 依赖、不执行完整统计测试，也不批准科学结论。

在项目根目录的 PowerShell 中，先确认宿主 Python 3.13.7 和 R 4.4.1 可用，替换以下实际 R 路径。保留 `requirements.lock` 和 `renv.lock`；`--restore` 缺锁即失败，不生成替代锁。

```powershell
python --version
D:/R/bin/Rscript.exe --version
python scripts/bootstrap.py --restore --rscript D:/R/bin/Rscript.exe
.\.venv\Scripts\python.exe -X utf8 scripts/health_current.py
$env:LC_ALL = 'English_United States.utf8'
$env:LANG = 'English_United States.utf8'
D:/R/bin/Rscript.exe --vanilla scripts/check_r_lock.R . r_lock_actual_current.json
.\.venv\Scripts\python.exe -m epistat doctor --all
.\.venv\Scripts\python.exe scripts/research_skills.py doctor
.\.venv\Scripts\python.exe scripts/research_skills.py route --stage idea --study survey_mi_interval_v1
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_research_skills.py tests/test_capability_engineering_v1.py
```

若项目技能目录缺失，可从研究内固定快照恢复整个目录（不仅恢复入口）；不得覆盖本机已有不同版本：

```powershell
New-Item -ItemType Directory -Force .agents/skills | Out-Null
Copy-Item -Recurse studies/survey_mi_interval_v1/baseline/runtime_sources_post_cap_v1/.agents/skills/epistat-research .agents/skills/
Get-FileHash .agents/skills/epistat-research/SKILL.md -Algorithm SHA256
.\.venv\Scripts\python.exe -X utf8 scripts/health_current.py
```

入口预期 SHA-256 为 `136c66c6cc2b49a34b2a2fe8e163073bcbd06a333c1c2d6b045cef53c51909ef`；健康检查也比较快照内其他四个文件。若锁定版本 `renv` 已在宿主 R 内但不在项目库，恢复脚本仅在版本与锁一致时复制该宿主包到 `.r-library`；其他情况明确报错，不修改系统库。

恢复过程使用网络，版本不可取得、包构建或下载失败时必须保留日志；不能因此宣称精确恢复。研究命令使用项目 `.venv`，R 包写入 `.r-library`。独立嵌入环境的固定模型准备使用网络，后续查询离线：

这里的测试集需要 `validation_inputs/legacy_book.json`；该历史夹具从 `studies/survey_mi_interval_v1/workflow/reviews/capability-engineering-v1-context1/m/validation_inputs/legacy_book.json` 恢复，SHA-256 为 `a84b20758acefd1b42ff104add1c9a587b13fb4919902dc443656552942847c8`。PowerShell 下测试必须显式启用 UTF-8；该测试结果不代替统计核心或独立 R 对照。

```powershell
.\.venv\Scripts\python.exe scripts/setup_knowledge.py --restore
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
.\.venv\Scripts\python.exe -m epistat index survey_mi_interval_v1 --mode hybrid
.\.venv\Scripts\python.exe -m epistat search survey_mi_interval_v1 'survey imputation variance' --mode hybrid --limit 3
.\.venv\Scripts\python.exe -m epistat context survey_mi_interval_v1 'sampling design missing covariates' --mode hybrid --limit 3
```

缺失模型或陈旧索引时，混合查询应报错；不能把文件存在当成检索通过。示例开发运行及参数以 [interval runtime](interval_runtime.md) 为准，使用 development 只做限定开发，不能改变 formal 请求以绕开拒绝。

若曾复制不完整知识环境，`pip` 可能错误地认为锁定版本已安装。导入检查失败时先核对缺失包，再在知识环境内单独重新安装锁定版本。例如本机实际需要：`.\.venv-knowledge\Scripts\python.exe -m pip install --force-reinstall --no-deps transformers==5.19.0`；之后重新执行离线索引与查询，不把安装成功当作检索成功。

文档工具由 Codex 工作区依赖工具解析，以下路径及版本须替换为本机实际返回值。使用新配置和新 receipt，保留旧配置与历史导出。`--renderer` 下载并校验固定便携版；该步骤不会安装系统 Office。

```powershell
.\.venv\Scripts\python.exe scripts/setup_tools.py --bundle-root C:/Users/Administrator/.cache/codex-runtimes/codex-primary-runtime/dependencies --skill-root C:/Users/Administrator/.codex/plugins/cache/openai-primary-runtime --bundle-version 26.1026.10807 --renderer --config config/tool_runtime_20261101.json --receipt config/renderer_receipt_20261101.json
.\.venv\Scripts\python.exe -X utf8 scripts/export_reviewed_document_v2.py --study survey_mi_interval_v1 --input studies/survey_mi_interval_v1/manuscript/development_export_manifest_reviewed_v3.json --runtime config/tool_runtime_20261101.json --format docx
```

每次导出必须独立逐页查看并登记视觉验收；新稿必须先有对应内容、数字和引用的独立审查，不能借用旧清单的验收。旧审查记录保留原指纹，输入失效后不自动重获当前验收。

`epistat doctor --all` 仍读取历史 `config/tool_runtime.json`，所以在旧版文档技能路径不存在时可能报告 `incomplete_tools`；这不检查上述显式新配置。请同时查看实际 Word 导出日志与逐页验收记录。2026-11-01 的新包装器已执行并渲染 15 页，但第 5 页保留了后来发现的 MAR 条件遗漏，因此该导出登记为需修订，不能作为已接受论文。

## 续接核验与实验性固定快照

本轮逐项结果、独立审查、待处理缺口和校验值见 [续接交付与接手说明](../studies/survey_mi_interval_v1/workflow/continuation_delivery_v1.md)。独立重放使用项目 `.venv` 启动项目 R 和 `.r-library`；R 4.4.1 对几个以 R 4.4.3 构建的包给出版本提示，成功重放不等于完全相同的二进制环境。旧论文 Word 未通过新的内容验收。

`scripts/evidence_snapshot_v2_experimental/snapshot_cli_v2.py` 是独立、显式选用的试验入口，不改动旧快照；通过 `--study-path <研究目录> create --selection <JSON>` 固定已明确登记的文件、角色、位置和 SHA-256，通过 `validate --snapshot <研究相对路径>` 验证其固定副本。它不自动集成任务账本；若实际读取原文件，必须同时绑定原文件。验证固定字节不表示原文已阅读、论断受支持、材料公开或科学审查通过。项目深路径下的文献检索及同 DOI 论断合并仍有未修复缺陷。
