# 存储维护

可编辑成果按“当前最佳”管理。先完成候选版检查，再替换原路径，最后清理无依赖的旧产物；不能以时间戳替代质量判断。研究结果只变更展示入口，不改写已完成运行的身份、配置、结果或校验值。当前结果和审查仍依赖的历史文件不属于可删除副本。

在项目根目录执行：

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts/storage_cleanup.py
.\.venv\Scripts\python.exe -X utf8 scripts/storage_cleanup.py --apply
```

默认只预览。执行时重新生成候选清单，逐项验证项目边界、文件大小和 SHA-256，跳过账本中正在运行的任务。清理范围为代码字节缓存、明确命名的测试临时目录、当前索引之外的旧索引有效载荷，以及有来源凭据且已解压的安装包。旧索引的元数据保留，说明内容曾存在；它不代表旧索引仍可检索。

已人工确认被合格新版替代的导出登记在 `config/storage_retention.json`。只有替代版仍为 accepted、产物校验值匹配，且待清理版为 generated_unverified 时才清理其 build/output/qa；旧审查和来源元数据保留。较新的未通过审查版本不能替换合格旧版。该清单不自动推断其他稿件的优劣。

固定维护记录位于 `workflow/tasks/storage-maintenance/current.json`。记录含被删除文件的路径、大小、SHA-256 和原因；再次执行会覆盖这份维护记录。缓存可能随使用重新生成，这是正常现象。

本次额外对大型静态库与非活动研究结果使用 Windows 文件系统透明压缩：文件路径和可读内容不变，压缩前后逐文件核对 SHA-256。逻辑文件大小和实际磁盘占用是两个指标。压缩记录保存在 `workflow/tasks/storage-maintenance/compression_current.json`；这不是删除运行依赖，也不更改统计结果。

后续每次任务交付时按 AGENTS.md 执行替换和清理。本维护脚本不创建后台定时任务，不自动判定论文质量，不删除原始数据或正在执行的研究。
