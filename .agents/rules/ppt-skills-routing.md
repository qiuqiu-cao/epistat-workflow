# PPT 三大技能协同分工与合规路由规则

本工作区 `.agents/skills/` 已挂载三套互补的演示文稿工程与逆向重构技能，统一使用 `config/tool_runtime.json` 登记的文档 Python（`codex-primary-runtime\dependencies\python\python.exe` + `.tools/doc-pydeps`）与 Node.js v24 运行时，**严禁修改统计学 `.venv` 或调用外部图像/云端 API**：

1. **`ppt-effects`（学术导航与 Morph 平滑配方主力 · MIT/CC-BY-4.0）**：
   - 适用：制作带原生 `<p159:morph/>` 纵横双轴平滑动画的学术答辩/挑战杯路演 PPT，或通过 `epistat export --format pptx` 绑定 SHA-256 核验清单直接导出。
2. **`ppt-master`（原生 OOXML ↔ SVG 逆向重构与全要素精修主力 · MIT, 78.2k★）**：
   - 适用：将任意现有 `.pptx` 逆向反编译为逐页可编辑 SVG 与结构清单（`scripts/agy_workspace_bridge.py decompile`）、从截图/参考稿提取可复用母版模板（`Create Template` / `Image to PPTX`）、或将自定义 SVG 编译为 100% 原生 DrawingML 形状的正式参赛/发表级 `.pptx`。
   - 注意：严禁修改 `.agents/skills/ppt-master/` 下的上游归属文件（`SKILL.md` / `LICENSE` / `SPONSORS*.md`），始终通过 `scripts/attribution_guard.py` 完整性门禁。
3. **`open-kimi-ppt`（YAML `.pptd` 双向逆向与本地浏览器交互编辑沙盒 · 附第三方资产边界声明）**：
   - 适用：使用精简 YAML DSL（`.pptd` v2 + 原生 ECharts 风格可编辑图表 `bar/line/pie/radar/sankey`）快速搭建幻灯片、通过 `scripts/pptx_to_pptd.py` 逆向解析现有 `.pptx` 为 `.pptd`、或在本地离线可视化编辑器（`127.0.0.1:55173`）中拖拽微调。
   - 合规边界：因内置 `editor/neo-ppt/` 与 `pptd_wasm_bg.wasm` 系非官方本地化前端资产（详见 `THIRD_PARTY_AND_COMPLIANCE_NOTICE.md`），严格限定在本地离线（`--no-sign`）用于版式探索、结构逆向学习与内部草稿预览；正式对外提交件优先由 `ppt-effects` 或 `ppt-master` 产出。
