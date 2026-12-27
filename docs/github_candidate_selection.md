# GitHub 技能与工具候选筛选

核实日期：2026-10-08（Asia/Shanghai）。执行者：`/root/github_scout`。本记录仅完成公开来源筛选和静态可行性检查；安装、项目适配和试验由后续任务实施。本记录不提升正式方案、全文已读、论断支持或创新状态。

## 选择结果

优先补充已有固定来源中的 **EDA 本地诊断工具**与 **引用处理工具**，再增加 **Pandoc 便携版和精选 CSL 样式**。这些候选补上可执行缺口；现有文献、方案、实验、写作主方法继续使用。公开库的自称验证、星数和覆盖数量不是本项目验收证据。

| 候选 | 决定与项目用途 | 版本、许可、依赖 | 重复与边界 |
|---|---|---|---|
| K-Dense `exploratory-data-analysis` | 推荐补保留；对派生 CSV 检查 schema、缺失、实体跨划分重叠、离群影响 | 现有 commit `92ace75ac21efe19a620434e0ca4e356081fe807`；MIT；CSV/TSV/JSON 核心只用 Python 标准库，3.11+ | 项目原有抽样/插补推断不变；工具只给无权重诊断，不能充当 survey 估计、MAR 检验或自动清洗 |
| K-Dense `citation-management` | 推荐补保留；BibTeX 去重、字段/引用键验证、公共 DOI/PMID 提取 | 同一固定 commit；MIT；格式化为标准库，验证及公共获取需 requests；当前项目 Python 3.13.7 和 requests 2.34.2 满足基本条件 | 现有 PubMed/Crossref 搜索已有实现；新增作用集中在 BibTeX 和引用一致性，避免再造文献数据库或替换证据账本 |
| K-Dense `scientific-critical-thinking` | 条件保留：对锚点论文或科学主张做位置明确的证据评估 | 同一固定 commit；MIT；纯文本不需额外 API | 与现有审稿/统计技能重叠，按具体缺口调用；不注册另一主流程；可选 OpenRouter 图片调用由 Mermaid/本地图形替代 |
| `jgm/pandoc` | 推荐项目本地 portable 工具；将经审查的 Markdown + 文献文件转为 DOCX/HTML，并离线排引文 | release `3.12`，tag commit `381230ee36d8fa871c28f8982e22579f1a8f723b`；GPL-2.0-or-later；Windows x86_64 ZIP | 现有 Word/PPT 导出继续保留；新增价值是通用稿件转换和 CSL 引文排版。转换成功不等于视觉验收 |
| `citation-style-language/styles` | 推荐精选本地样式：NLM/Vancouver、APA 7、GB/T 7714-2015 数字制 | commit `0151fd1ed467ec54f4f2554d68fce9ccc6ff0118`；CC BY-SA 3.0；XML 无执行依赖，由 Pandoc citeproc 处理 | 样式不能核实文献或支持主张；目标期刊仍需核查最新作者指南，GB/T 2015 样式不能自动声称满足其他版本 |
| 旧名称 `scientific-skills` / `pubmed-database` | 不采用不可核实名称 | 当前实际库是 `scientific-agent-skills`；该固定版本没有 `skills/pubmed-database/SKILL.md`（HTTP 404） | PubMed 功能位于 `citation-management/scripts/search_pubmed.py` 和相应参考，不为旧名另装重复库 |

K-Dense 推荐部分来自项目已经核实的固定库，本次 API 返回的 main SHA 与现有 SHA 相同。无需整体换版本或把 177 个入口全部注册。[固定来源](https://github.com/K-Dense-AI/scientific-agent-skills/tree/92ace75ac21efe19a620434e0ca4e356081fe807)、[许可](https://github.com/K-Dense-AI/scientific-agent-skills/blob/92ace75ac21efe19a620434e0ca4e356081fe807/LICENSE.md)。

## 用户图中的八类能力

| 能力 | 项目落点与新增作用 |
|---|---|
| 文献检索 | 保留 epistat PubMed/Crossref 获取与检索日志；引用技能提供字段标签/公开元数据辅助 |
| 文献总结 | 现有 ARS Codex 与 Nature 主方法；critical-thinking 只帮助区分报告完整性、偏倚和证据确定性 |
| 方案设计 | 现有 experimental-design、ARIS 和 Paper-WorkFlow；此次不以名称重复添加新设计框架 |
| 代码生成 | 当前 Codex + 项目 Python/R 接口；EDA/BibTeX CLI 给可复用代码单元 |
| 实验执行 | 既有 epistat 与 R survey/mice/mitools；EDA 作为运行前派生数据检查，不替换统计核心 |
| 结果分析 | 本地 EDA 检查缺失、划分与分布异常，配合原有设计方差、MI、有限 df 和 MC 误差规则 |
| 写作 | 现有 Paper Writing / PaperSpine；引用技能补上稿件引用键与 BibTeX 一致性检查 |
| 排版 | Pandoc + CSL 增加离线引文和稿件转换，随后使用既有文档运行时逐页渲染验收 |

## 保留和接入建议

在 `third_party/research-skills/scientific-agent/` 扩充原始文件、许可证、文件指纹与确定性恢复 ZIP；项目原生入口写适配规则。EDA 保留完整工具包及所需共同模块，避免单独拷贝一个 CLI 后漏掉 `_common`、`_capabilities`、`_tabular` 或 `_structured`；优先运行 CSV/JSON 核心，不安装无用的 omics/image 可选库。[EDA 原始入口](https://github.com/K-Dense-AI/scientific-agent-skills/blob/92ace75ac21efe19a620434e0ca4e356081fe807/skills/exploratory-data-analysis/SKILL.md)。

引用包至少保留 `_common.py`、`format_bibtex.py`、`validate_citations.py`、`doi_to_bibtex.py`、`extract_metadata.py`、`search_pubmed.py` 及对应参考。Google Scholar 爬取需要额外 scholarly 且容易被拦，不作为依赖；OpenAlex 本次无需启用。CLI 通过参数数组运行，输出到新的派生文件。其 `--check-dois` 只确认注册/可解析性，调用代码未比较已有条目的题名、作者和年份，必须由项目核查规则补充；不能登记成“全文已读”或“论断支持”。[引用入口](https://github.com/K-Dense-AI/scientific-agent-skills/blob/92ace75ac21efe19a620434e0ca4e356081fe807/skills/citation-management/SKILL.md)、[验证实现](https://github.com/K-Dense-AI/scientific-agent-skills/blob/92ace75ac21efe19a620434e0ca4e356081fe807/skills/citation-management/scripts/validate_citations.py#L417)。

PubMed 脚本的总匹配数写在 stderr，JSON `count` 是实际返回记录数。因此保留项目搜索账本的总数、日期范围、返回量和截断信息；该工具不解决穷尽检索。`format_bibtex.py` 会写出指定路径，调用层必须防止覆盖原件和已有派生结果。

Pandoc 使用官方 Windows ZIP（42,114,462 字节），SHA-256 `2a77ebc2517d13e95056e76b1cd5b574cfe958ac61aa6058117d80c22ca19b79`。建议解压到项目 `tools/`，用显式可执行路径调用，保留 COPYING 和获取收据，不改系统 PATH、不运行 MSI。DOCX/HTML 试验不需 TeX；PDF 仍按本项目既有渲染链验收。[官方 release](https://github.com/jgm/pandoc/releases/tag/3.12)、[Windows ZIP 使用方式](https://pandoc.org/installing.html#windows)、[引文手册](https://pandoc.org/MANUAL.html#citations)。

CSL 推荐直接保留三个独立样式，连同 README、作者/贡献者信息和 CSL 归属；不改原始 XML。[官方样式库许可说明](https://github.com/citation-style-language/styles/blob/0151fd1ed467ec54f4f2554d68fce9ccc6ff0118/README.md#licensing)。

| 样式文件 | SHA-256 |
|---|---|
| `nlm-citation-sequence.csl` | `492f7935df42054b33d515f7275122f419780df990ea35925dcbbff0fecf1137` |
| `apa.csl` | `3917def5fc951b104d64216c3373096042368b9704ba269ca83c14ebaba889fc` |
| `china-national-standard-gb-t-7714-2015-numeric.csl` | `d9cd04f94bc21a99dc320d0a2230d5a1fb47e3634c17c5820cf975c40db3c0c7` |

该固定版本的 `vancouver.csl` 不存在；`dependent/vancouver-nlm.csl` 是指向 `nlm-citation-sequence.csl` 的别名。只取别名会缺少实际排版定义。三个独立样式已做 XML 元数据、父依赖和结构检查，尚未做渲染试验。

## 具体可执行试验和验收

1. **EDA**：用明确标为 `synthetic_fixture` 的小 CSV，设置已知缺失比例、同一实体出现在 train/test 和一个异常值，执行 profile、missingness/leakage 与 sensitivity。独立核对行数、缺失分母、重叠数量；检查原输入指纹不变、日志无原始行/实体值；再用项目已有 NHANES 派生文件检验读取兼容。所有诊断标记为无权重，不作总体估计。
2. **引用处理**：从公共文献或现有经核实 bibliography 的派生副本生成 BibTeX，加入同 DOI 不同键的重复条目和缺失年份/未定义引用键。验证去重、错误检出及输入不变；网络只用公开 DOI/PMID，小规模检索记录原始响应、时间、指纹和覆盖范围。题名/作者/年份人工或项目规则复核，运输失败保持 UNVERIFIED。
3. **critical-thinking**：对一篇已取得的公开锚点论文形成“来源位置—发现—主张影响—修复建议”表，单独检查观察关联是否被写成因果、报告清单是否被误作质量评分。仅在任务确有该缺口时完成此试验，不为下载该材料声称科研收益。
4. **Pandoc/CSL**：用经审查的两条公共引文和一个无实证结论的演示段落，离线转出 NLM、APA、GB/T 三套 HTML 与 DOCX。检查重复引用号码、引文-文献表一致性、中文字体及特殊字符；使用已有文档运行时渲染 DOCX，逐页看图，再登记视觉验收。此试验是排版演示，不是论文结果。

上述均为建议验收标准，**本筛选任务未执行这些试验**。后续任务应将“已下载”“可调用”“作用已实测”“内容与视觉验收”分别记录。大型库宜在项目保留有用文本、共同模块、模板、测试与恢复包，无关平台、宣传大图和固定外部模型调用不接入。

## 当前证据缺口

- 推荐 CLI 尚未在 Windows 运行；静态依赖分析和当前 Python/requests 版本只能证明试验可行，不能证明兼容。
- EDA 的原生文件限制与 Windows ACL 的效果未实测；默认 token 是假名而非匿名化。
- CSL 未据目标期刊作者指南核查，也未逐页渲染。Pandoc 转换存在格式保真范围，复杂表格需既有导出工具处理。
- 上游方法参考中的报告规范、API 与统计论断尚未逐项重新核查；此处筛选不将其自述验证提升为本研究证据。
- 无新正式研究、未开展 formal 模拟、未确认创新、未读取研究全文、未产生可投稿稿件。

本次远程文件指纹和阅读范围见同目录 `remote_source_checks.json`；本地输入、操作及输出指纹见 `execution.json`。
