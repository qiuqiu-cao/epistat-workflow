# 本工作区离线运行与逆向桥接说明（`ppt-master` v6.9.0, MIT）

> **完整性红线**：`SKILL.md`、`LICENSE`、`SPONSORS.md`、`SPONSORS_CN.md` 及上游 `scripts/` 门禁文件均保持 100% 官方原貌未改动（通过 `attribution_guard.py` 零误差校验）。请勿删改上游归属声明。

## 一、本机免安装一键桥接入口（`scripts/agy_workspace_bridge.py`）

使用 `config/tool_runtime.json` 登记的文档 Python 运行时（自动挂载 `.tools/doc-pydeps` 中的 `PyYAML` 及便携版 LibreOffice + Poppler，不污染统计 `.venv`）：

```powershell
# 1) 环境与官方完整性门禁自检
& "C:\Users\Administrator\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" .agents/skills/ppt-master/scripts/agy_workspace_bridge.py doctor

# 2) 逆向拆解任意 .pptx → 可编辑逐页 SVG + 动画/备注/结构清单 (--roundtrip)
& "C:\Users\Administrator\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" .agents/skills/ppt-master/scripts/agy_workspace_bridge.py decompile <input.pptx> -o workflow/ppt_workspace/<deck_svg_dir>

# 3) 将修改后的 SVG 编译回原生可编辑 DrawingML .pptx + OPC 校验 + 无头 PNG 总览图质检
& "C:\Users\Administrator\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" .agents/skills/ppt-master/scripts/agy_workspace_bridge.py compile workflow/ppt_workspace/<deck_svg_dir> --roundtrip -o workflow/ppt_workspace/<rebuilt.pptx> --qa-dir workflow/ppt_workspace/<qa_pngs>
```

## 二、科研数据与无外部 API 约束（`AGENTS.md`）

- 禁用 `scripts/image_gen.py` 中的外部图像 API（Gemini / OpenAI 等）；概念图使用原生 SVG / DrawingML 矢量绘制，定量统计图由本研究核实的 Python / R 代码生成。
- 交付前必须通过无头渲染逐页目视检查 PNG 预览图，确保零文字截断、零遮挡、零数据编造。
