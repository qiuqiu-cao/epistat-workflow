# 第三方资产与合规使用边界声明（`open-kimi-ppt`）

1. **来源与固定指纹**：
   - 原始项目：`Binaryify/open-kimi-ppt-skill`（v1.3.0，原仓库已因版权原因清空）。
   - 当前拉取镜像：`jinwyp/open-ppt-skill`（固定 commit：`07eeaadcb04c`，归档 SHA-256：`8e778dde5c3810b14220249c00da619bc23dea66e6b51e22e1f57aacaee78955`）。
2. **混合许可边界（遵循本仓库 `docs/research_skills.md` 审计准则）**：
   - 外围 CLI 与脚本声明为 `MIT`；但 `editor/neo-ppt/` 前端静态镜像及 `pptd_wasm_bg.wasm` 系社区对 Kimi Slides 网页端公开前端资源的逆向本地化提取，并未获得月之暗面（Moonshot AI）官方授权。
   - **本工作区严格限定边界**：仅用于本机 `127.0.0.1` 纯离线版式研究、`.pptx ↔ .pptd` 结构逆向学习与个人交互草稿预览；**正式对外参赛提交件、公开发表学术材料与软著交付件一律使用 100% 纯净开源许可的 `ppt-effects` 或 `ppt-master`（MIT）生成**。
3. **零外传与环境隔离**：
   - 默认强制启用 `--no-sign` 本地离线导出，严禁配置 `KIMI_COOKIE` 或向 `www.kimi.com` 发送未发表文稿与研究数据。
   - 严禁运行任何全局 `pip install --user` 或 `npm install -g`；统一由 `config/tool_runtime.json` 中的文档 Python/Node 运行时驱动。
