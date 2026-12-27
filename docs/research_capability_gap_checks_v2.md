# 选题、创新与论文质量补强接口

原有 `idea-development`、`innovation-audit`、`paper-quality` 入口仍负责阶段路由；计划包不是执行成果。新版另提供经过当前研究验证的检查：

```powershell
.venv/Scripts/python.exe -X utf8 scripts/research_gap_gate_v2.py --mode portfolio --input studies/survey_mi_interval_v1/protocol/candidate_portfolio_v2.json --root . --base studies/survey_mi_interval_v1
```

三个模式为 `portfolio`、`quality`、`coverage`。实际贡献卡、候选决策、反证实验、同目标和同信息比较、逐项评价、失败计数和文件指纹由研究者完成，程序检查结构和源字段。完整规范和经过返修的限制见研究内 `protocol/gap_gate_usage_v2.md`；实际实施、63项测试、独立压力测试和安装记录见研究的版本化workflow证据。

外部原文与元数据须在固定 `source_catalog` 中具有唯一source_id，并匹配对应原件或元数据文件路径和SHA。原文内容与证据位置仍须实际阅读，元数据不能支持算法或证明。程序不授予科学成立、原创性或正式研究批准。

本版本新增独立CLI，保留旧入口的原始字节。新任务绑定实际使用的版本与固定输入；旧研究、数据、冻结运行和验收历史不迁移、不复用为新正式审批。
