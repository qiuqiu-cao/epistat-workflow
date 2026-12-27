---
name: fullstack-dev-craft
description: >-
  Disciplined full-stack software engineering, systematic debugging, TDD, security hardening,
  API contract design, code simplification, skeptical verification, and local web application
  testing skill (adapted from obra/superpowers [MIT], addyosmani/agent-skills [MIT], and
  anthropics/skills/webapp-testing [Apache-2.0]). Activate when architecting, developing,
  refactoring, hardening, debugging, or verifying full-stack applications, backend APIs,
  CLI tools, or standalone software deliverables.
---

# Fullstack Dev Craft（全栈软件开发、安全加固与闭环验证工程技能）

本技能精选并融合了 GitHub 三大高星开源软件工程技能库：
- **`obra/superpowers`（MIT）**：计划拆解、TDD、系统化根因追踪、纵深防御、完工前证据门禁；
- **`addyosmani/agent-skills`（MIT，119.9k★）**：安全加固（Security & Hardening）、API 与接口契约设计、反过度工程的代码简化（Code Simplification）、质疑驱动独立验证（Doubt-Driven Development）；
- **`anthropics/skills/webapp-testing`（Apache-2.0）**：本地 Web 服务启停与真实浏览器闭环验证。

已针对本工作区（Windows PowerShell、`.venv` Python 环境、前后端 DOM/API 契约保护及原生 `browser` 子代理）完成本地化适配。

---

## 一、双轨运行模式（快速原型/精准修复 vs 正式交付封板）

### 模式 1：快速原型 / 精准修 Bug（Fast Build / Surgical Fix — 默认）
- **适用场景**：小需求迭代、单点 Bug 修复、局部重构或工具脚本编写。
- **轻快但守底线**：不强行写长篇大论的设计文档或繁琐计划文件；直接做到三件事——① **先盘点影响面契约**（不破坏既有 DOM `id`/`data-*`/API 字段/测试），② **定位根因再动手**（拒绝盲猜打补丁），③ **跑过相关单元测试确认真实绿灯**。

### 模式 2：正式交付封板（Production Ship Gate — 完整应用/大改造交付）
- **适用场景**：新功能上线、完整 Web 应用/CLI 交付、或涉及数据持久化与安全边界的重构。
- **必过四重门禁**：
  1. **契约与全量回归**：全量 `pytest` / 构建测试 `0 failed`；
  2. **安全与简化复核**：对照安全加固与代码简化清单清除注入/路径穿越/XSS/密钥泄露与偶然复杂度；
  3. **独立质疑复核（Doubt-Driven）**：关键架构或高风险改动经独立上下文审查挑战边界假设；
  4. **真实浏览器与产物收口**：本地拉起服务并委派原生 `browser` 子代理做真视口点击与截图核验；清理 `__pycache__` / 临时产物，单最佳版本路径与 SHA-256 一致。

---

## 二、软件与前端 5 技能清晰分工（避免冲突调用）

- **后端、API 契约、安全、TDD、根因调试、代码简化、浏览器 E2E 闭环** → **`fullstack-dev-craft`（本技能）**
- **前端代码架构、React/Next.js 性能（70 条）、状态管理、WCAG 2.2 AA 工程实现** → `frontend-engineering-craft`
- **临床/科研工作台与结构化系统视觉设计（离线 BM25 + CSS Tokens）** → `ui-design-studio`
- **现有界面定向审美精修、审查、动效、文案与加固** → `impeccable`
- **全新对外展示页/官网/创意艺术指导** → `taste-skill`（`design-taste-frontend`）

---

## 三、七大工程铁律与执行闭环

### 1. 契约先行与零回归改造（Contract-First & API Design）
- 修改前端或后端前，先梳理既有 DOM `id`/`data-*`/事件类名、REST/WSGI JSON 字段、错误信封格式与单元测试断言（详见 [superpowers-writing-plans.md](./references/superpowers-writing-plans.md) 与 [addy-api-and-interface-design.md](./references/addy-api-and-interface-design.md)）。
- 视觉重构必须 100% 兼容既有业务状态机，严禁为改外观破坏底层选择器或数据流。

### 2. 测试驱动与纵深防御（TDD & Defense-in-Depth）
- 新功能与边界修复同步补充 `pytest` 自动化测试（覆盖正常路径、空/畸形/超长输入边界与安全守卫），遵循“可测断言 → 最小实现 → 回归全绿”（详见 [superpowers-test-driven-development.md](./references/superpowers-test-driven-development.md) 与 [superpowers-defense-in-depth.md](./references/superpowers-defense-in-depth.md)）。

### 3. 根因追踪式调试（Root-Cause Systematic Debugging）
- 遇报错或 UI 异常严禁盲猜补丁：先复现并读取完整堆栈/控制台日志 → 逆向追踪数据流定位污染源 → 在根源处修复并加防回归测试（详见 [superpowers-systematic-debugging.md](./references/superpowers-systematic-debugging.md) 与 [superpowers-root-cause-tracing.md](./references/superpowers-root-cause-tracing.md)）。

### 4. 安全与边界加固（Security & Hardening）
- 所有外部输入（路径、查询词、表单、文件上传、JSON 载荷）在边界严格校验；防御路径穿越与符号链接/Windows junction 越界、命令注入、XSS、SSRF 与硬编码密钥（详见 [addy-security-and-hardening.md](./references/addy-security-and-hardening.md)）。

### 5. 反过度工程简化（Code Simplification）
- 功能跑通后主动审视是否有过度抽象、死代码或重复逻辑；在不改变行为与契约前提下做减法，让代码更直白易维护（详见 [addy-code-simplification.md](./references/addy-code-simplification.md)）。

### 6. 本地 Web 服务与真实交互验收（WebApp Live Verification）
- 后端/WSGI 路由用 `pytest` 快检；视觉与交互核验可借助 [scripts/with_server.py](./scripts/with_server.py) 或守护进程拉起本地服务后，**直接委派原生 `browser` 子代理**访问 `http://127.0.0.1:<PORT>` 检查渲染、控制台报错与交互闭环（不以 `curl` 代替视觉 UI 审查；详见 [anthropic-webapp-testing.md](./references/anthropic-webapp-testing.md)）。

### 7. 完工前证据门禁与质疑复核（Verification Before Completion & Doubt-Driven）
- **铁律**：`NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE`（详见 [superpowers-verification-before-completion.md](./references/superpowers-verification-before-completion.md) 与 [addy-doubt-driven-development.md](./references/addy-doubt-driven-development.md)）。汇报完成前必须亲眼核对本轮刚跑过的真实退出码、测试计数与截图/产物状态。

---

## 四、按需查阅上游原文参考（`references/`）

- 计划与执行：[superpowers-writing-plans.md](./references/superpowers-writing-plans.md) / [superpowers-executing-plans.md](./references/superpowers-executing-plans.md)
- TDD 与纵深防御：[superpowers-test-driven-development.md](./references/superpowers-test-driven-development.md) / [superpowers-defense-in-depth.md](./references/superpowers-defense-in-depth.md)
- 根因调试：[superpowers-systematic-debugging.md](./references/superpowers-systematic-debugging.md) / [superpowers-root-cause-tracing.md](./references/superpowers-root-cause-tracing.md)
- 安全加固与 API 契约：[addy-security-and-hardening.md](./references/addy-security-and-hardening.md) / [addy-api-and-interface-design.md](./references/addy-api-and-interface-design.md)
- 代码简化与质疑驱动验证：[addy-code-simplification.md](./references/addy-code-simplification.md) / [addy-doubt-driven-development.md](./references/addy-doubt-driven-development.md)
- 完工门禁与代码审查：[superpowers-verification-before-completion.md](./references/superpowers-verification-before-completion.md) / [superpowers-requesting-code-review.md](./references/superpowers-requesting-code-review.md)
- 本地 Web 应用测试：[anthropic-webapp-testing.md](./references/anthropic-webapp-testing.md) / [with_server.py](./scripts/with_server.py)

---

## 五、上游原文参考的本工作区覆盖边界（Local Overrides）

`SKILL.md` 与仓库根目录 `AGENTS.md` 始终优先于 `references/` 中的上游原文摘录：
1. **禁用外部跨模型 CLI 与私有材料外传**：`addy-doubt-driven-development.md` 中要求调用外部 `gemini`/`codex` CLI、`which` 或 `/tmp/` bash 管道的步骤在本工作区**一律禁用**；统一改用当前 Codex 原生独立上下文子代理执行质疑复核，未经用户明确授权绝不向外部服务发送工作区代码或文稿。
2. **禁止向 `.venv` 安装 Playwright**：`anthropic-webapp-testing.md` 中的 `playwright.sync_api` 与 `/tmp/inspect.png` 示例在本工作区统一由原生 `browser` 子代理替代，禁止执行 `pip install playwright` 污染 `.venv` 统计环境。
3. **跳过未引入的上游脚手架与死链**：本工作区无 `.git` 仓库且遵循单最佳版本规则，忽略 `superpowers-*.md` 中的 `git worktree`、`docs/superpowers/plans/YYYY-MM-DD-*` 日期副本及未引入脚本/子文件（`sdd-workspace`、`task-start`、`task-done`、`review-package`、`find-polluter.sh`、`code-reviewer.md`、`writing-good-tests.md`），并忽略 Addy 摘录中未引入的相对链接（`references/hardening-patterns.md`、`../../references/security-checklist.md`、`../../references/orchestration-patterns.md`）。
