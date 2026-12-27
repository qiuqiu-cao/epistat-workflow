# 选题方法集成独立工程审阅

结论：**返修（revise）**。审阅对象为 `integration_v1/manifest.json` 指定冻结集成，26 个条目的 SHA-256 全部匹配。审阅者为 `/root/integration_reviewer`；本审阅不审批科学创新、正式研究方案或候选选题。

四项验收结论依次为：通过、通过、未通过、通过。逐项原文及文件依据见同目录 `upstream_review.json`，原文取自账本而非作者总结。

固定来源可追溯：三个 README 的文本 SHA-256 均匹配；移除已披露的连接器末尾换行后，其 Git blob SHA 均与登记值吻合。NoviScl 与 CoI 许可文本存在，NOVA 许可文件未核实的边界被明确保留。CoI 的文献链结构与 NOVA 的迭代检索构思分别由 [CoI 摘要](https://arxiv.org/abs/2410.13185v5) 和 [NOVA 摘要](https://aclanthology.org/2025.findings-acl.1099/) 支持；本次未读论文全文，也未采用其性能宣传作为流行病学证据。

现有 idea 路由以预期哈希绑定四个本地参考，在输出前检查改动；计划状态仍为 `planned/UNVERIFIED`。未发现新增模型 API 或统计核心变更。证据快照的越界和内容修改已有有效拒绝测试。

必须修复的缺口：

1. **R1，P1：完成记录可绕过初始候选池。** `scripts/research_ideas.py:236` 只在可选 baseline 被传入时检查历史保留，CLI 的 `--baseline` 同样可省略（272 行）。删除被拒候选 C2 并同步删除初始 ID 后，不传 baseline 返回 `ok=true`；传真实 baseline 则拒绝。完成态必须要求固定基线，且将其内容哈希绑定到记录；缺失或被更换时不能声称保留检查通过。
2. **R2，P2：方法指纹只写不验。** `prepare` 在 55–56 行写入方法与模板哈希，但 `validate_cycle` 不读取该字段。删除绑定或将两哈希改成全零仍通过。必须核验绑定结构、限定路径和对应保存字节，并保留历史方法快照而非重绑旧记录。
3. **R3，P2：新增候选没有迭代登记也通过。** 218–224 行只检查迭代引用存在，245 行起只遍历旧候选。向基线后追加 C3、不更改迭代记录仍通过，违背适配说明第四步的明确要求。应要求每个新增分支有迭代、理由和检索/证据关联。

独立验证：以项目 `.venv` Python 在审阅输出隔离目录运行全部 14 个新增测试，**14 passed in 0.12s**。代码副本哈希与冻结文件一致，关闭 bytecode 和 pytest 缓存对外写入。另执行真实 prepare/validate 演示，产生计划态空包，没有虚构实际科研完成。负例输入在 `negative_fixtures/`，输出在 `negative_results.json`，执行命令与日志在 `focused_test_execution.json` 和 `focused_tests.log`。

复现命令（在项目根执行，最后参数使用尚不存在的审阅子目录名）：

```powershell
.\.venv\Scripts\python.exe -B workflow/tasks/idea-integration-review-20261107/attempt-001-876b65a1e40b/outputs/reproduce_review.py replay_check
```

复现程序的全部写入仍在分派 outputs 中。没有修改规范文件、冻结输入、上游候选输出或账本。作者报告的 103 个测试不冒充本审阅者的复现结果；本次未扩展到统计核心或独立 R 核对，因为该核心未变更。
