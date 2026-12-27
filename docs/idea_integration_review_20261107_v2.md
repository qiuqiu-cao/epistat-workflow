# 选题方法集成修复复审

结论：**accept，仅限工程集成验收**。冻结输入为 `integration_v2/manifest.json`；25 个条目哈希匹配，原四项验收条件逐项通过。R1–R3 均已复现确认修复，没有剩余阻断。完整原文、依据及关闭记录见 `upstream_review.json`。

独立验证结果：34 个定向测试通过（0.43 秒）；另用独立构造的合成记录完成 25 项正负对照及 2 项真实命令行检查，全部符合预期。这些独立记录未调用作者的测试 fixture。所有代码副本哈希与冻结候选一致；测试和复现写入均限定在本审阅 outputs。

- R1：完成态自动读取本研究内的 SHA-256 绑定初始池。缺少绑定、错误哈希、原池字节变化、跨研究池、自身完成结果或不一致的外传基线均拒绝。省略 `--baseline` 后删除被拒候选仍返回失败；完整记录返回成功。
- R2：计划态和完成态均核验 registry/method/template 的身份、保存字节及固定 registry 中的预期哈希。缺失、改哈希、调换路径、单独重算方法哈希均拒绝；后来修改当前方法文件不破坏历史快照验证。
- R3：新增分支必须具有明确 additions 记录、理由和链接到检索结果的证据。无记录或只列普通 candidate_ids 均拒绝；完整新增记录通过；悬空证据及检索未返回该证据均拒绝。

三个上游来源的固定提交、文本 SHA-256 和 Git blob SHA 再次核对一致，方法登记与首次审阅相同。先前独立检查的 [CoI 摘要](https://arxiv.org/abs/2410.13185v5) 支持文献链结构， [NOVA 摘要](https://aclanthology.org/2025.findings-acl.1099/) 支持迭代检索构思；此处不升级为全文阅读或性能复现。NOVA 许可文件仍明确未核实，未复制其代码。

`preparation.json` 记录真实 prepare/validate 演示，其结果保持 planned/UNVERIFIED。`canonical_target_checks.json` 显示 10 个规范目标仍与工程任务开始时的原始指纹一致，本审阅未作提升。统计核心、模型 API 与已有研究状态未被修改。

证据文件：`focused_tests.log`、`focused_test_execution.json`、`independent_results.json`、`cli_results.json`、`fixtures/`、`source_identity_checks.json`。从项目根复现时追加一个全新审阅子目录名：

```powershell
.\.venv\Scripts\python.exe -B workflow/tasks/idea-integration-rereview-20261107/attempt-001-25e2301c71ba/outputs/reproduce_rereview.py replay_check
```

哈希保证相对于保存绑定的完整性，不能证明事前注册，也不能阻止操作者协同改写整套材料。未重跑 89 项未受影响旧测试，未执行统计/R 核对或上游运行。此验收不确认选题新颖性、科学真实性、正式方案或临床价值；科学审批仍为 none。
