# clarify-research-idea：已安装的选题澄清技能

来源：[cpt13-g/clarify-research-idea](https://github.com/cpt13-g/clarify-research-idea)。安装范围为个人技能库，所有项目可使用；安装位置为 `C:/Users/Administrator/.codex/skills/clarify-research-idea/`。

已安装完整目录：`SKILL.md`、7 个 `references/*.md` 和 `agents/openai.yaml`。所有 9 个文件均与固定上游提交的 Git blob 校验值一致。版本、安装时间和文件 SHA-256 见 [安装记录](clarify_research_idea_installation.json)。这是文档型技能，未额外安装执行环境或配置付费模型 API。

## 在当前研究项目中使用

下一轮可输入：

```text
使用 $clarify-research-idea，结合当前项目的研究方案、文献矩阵和“范文拆解与有限延伸”策略，梳理第一篇论文的选题与证据路径。
```

材料已齐备时，也可要求一次性审查：

```text
使用 $clarify-research-idea 的 synthesize 模式，审查当前三个候选选题。
复用已有材料，比较最近相关论文、具体延伸、数据可用性、可检验贡献与失败条件。
区分已核实与暂定判断，输出 Research Idea Brief；尚未确认的选题保持暂定状态。
```

原技能默认 `guided` 模式，通过逐轮问题澄清任务、假设和证据。它侧重数据驱动与方法研究；应用到流行病与卫生统计学时，需要明确目标人群、目标参数、抽样设计、缺失假设和混杂因素，不强行把关联推断写成机器学习优化任务。

该技能服务于实验前的选题、锚点论文定位及研究假设审查；实际模拟和数据分析沿用当前 Python/R 工作流，论文写作沿用已有写作流程。本次完成安装，尚未启动新的选题审查或正式实验。
