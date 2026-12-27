# 经过内容审查的文档导出

当前文档运行环境由工作区依赖工具提供。固定源文件与显式环境JSON保留在研究中，不修改绑定历史任务的全局配置。`scripts/export_reviewed_document_v2.py` 复用原有数字、引用、输入指纹和独立内容审查门槛。

当前研究的Word复现命令如下；每次新导出仍须实际查看全部渲染页，不能沿用其他导出的视觉判定。

```powershell
.venv/Scripts/python.exe -X utf8 scripts/export_reviewed_document_v2.py --study survey_mi_interval_v1 --input studies/survey_mi_interval_v1/manuscript/development_export_manifest_reviewed_v3.json --runtime studies/survey_mi_interval_v1/baseline/runtime_environment_sources_v5/tool_runtime.json --format docx
```

`--format ris` 仅导出已绑定引用库，不进行Word视觉验收。环境来源、作者工具与渲染器实际执行证据见 `workflow/gap_manuscript_export_generated_v4.json` 及 `baseline/runtime_environment_sources_v5/provider_binding.json`。该入口不操作统计环境，不审批正式实验，不授予科学成立或外部同行评审状态。
