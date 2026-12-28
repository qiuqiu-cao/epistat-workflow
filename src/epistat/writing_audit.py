"""Read-only manuscript diagnostics. Text cues are revision prompts, never evidence verdicts."""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import re
from typing import Any

from .writing_render import TOKEN, numeric_modifier

# Writing order. The Markdown source retains the author's reading order.
MOVES = {
    "methods": "界定研究对象、目标量和比较方向。说明谁进入分析、如何处理缺失、怎样得到不确定性。",
    "results": "先交代分母，再在同段回答主问题并给出精度。用最可能改变解释的敏感性或反例收尾。",
    "discussion": "先解释主发现，再比较最接近的研究，给出竞争解释和可区分它们的证据。说明局限影响哪条结论。",
    "introduction": "从一个实际判断切入。指出已有研究在哪个人群、比较或目标量上无法回答，落到本次研究问题。",
    "abstract": "回到正文提取对象、设计、主比较、估计及不确定性。保留足以改变读者判断的限制，最后定标题。",
}
DEFAULT_DESIGN = "general"
DESIGNS = {
    "general": {
        "methods": "通用核查不预设研究设计。先按原方案确认设计、分析单位、时间范围及目标量所需的条件，再补查相应报告规范。",
        "discussion": "区分资料直接支持的描述与依赖假设的推断，说明未能识别的量和外推边界。",
    },
    "observational": {
        "methods": "区分来源人群、合格者与可分析者，说明测量时间、混杂调整和缺失假设。",
        "discussion": "比较选择、测量、混杂和反向关系。偏倚方向无法判断时说明原因，关联不推出干预效果。",
    },
    "survey": {
        "methods": "先交代抽样框、权重、层和 PSU，再界定亚总体、方差与有限设计自由度。",
        "results": "分开报告未加权人数与加权估计。若使用插补，说明分析分母变化及参数和设计方差的合并。",
        "discussion": "把目标人群覆盖、缺失选择和模型差异分开解释。近似的点估计不能验证 MAR。",
    },
    "simulation": {
        "methods": "按 ADEMP 说明每次有限总体的投影真值、抽样与重复方式、预定对比、失败定义及精度目标。",
        "results": "保留计划分母和失败数，分开成功条件指标与总体表现。配对差给配对 MCSE，并列完整数据参照。",
        "discussion": "区分相对差异与绝对校准。先看参照方法，再判断能否归因于缺失处理，说明未覆盖的设计情景。",
    },
}


def design_for_family(family: str) -> str:
    if family in {"survey_subpopulation", "complex_survey"}:
        return "survey"
    return family if family in DESIGNS else DEFAULT_DESIGN


def brief(design: str) -> str:
    lines = ["# 写作次序", "", "先用一句话写清读者需要判断什么，再列出会改变答案的结果和最强反例。"]
    for key, move in MOVES.items():
        lines += ["", f"## {key.title()}", move + DESIGNS[design].get(key, "")]
    return "\n".join(lines)


HEADINGS = {
    "abstract": r"abstract\b|summary\b|摘要|中文摘要",
    "introduction": r"introduction\b|background\b|引言|绪论|背景|前言",
    "methods": r"(?:(?:materials?|patients?|subjects?|data) and )?methods?\b|methodology\b|研究方法|资料与方法|对象与方法|材料与方法|方法",
    "results": r"results?\b|findings\b|研究结果|结果",
    "discussion": r"discussion\b|讨论",
    "conclusion": r"conclusions?\b|结论|结语",
    "references": r"references\b|bibliography\b|参考文献",
    "supplement": r"supplement(?:ary)?\b|appendi(?:x|ces)\b|附录|补充材料",
}
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
# Preserve exact tokens, signed numeric literals, comparisons, percentages and common reference forms.
# Keep isolated Unicode signs and exponents attached, even across a line break.
LITERAL = re.compile(r"(?:[+＋−－-]\s*)?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:[Ee][+＋−－-]?\d+)?")
# Keep longer compounds ahead of compatible prefixes such as 人 and participant.
_DURATION = r"hours?|days?|weeks?|months?|years?"
_CN_DURATION = r"小时|日(?!常)|天|周|月|年"
_KILO_UNIT = r"千(?:克|米|升|瓦|焦|帕|卡)"
UNIT_TEXT = (
    rf"个百分点|百分点|百分比|百分率|{_KILO_UNIT}|[%％‰‱]|"
    rf"人(?:\s*[-‐‑–·⋅])?\s*(?:{_CN_DURATION}|时|次)|例次|次数?|人数|人|名|例|条|{_CN_DURATION}|"
    r"(?<![A-Za-z])(?:percentage\s+points?|percent|"
    rf"(?:person|participant|patient)s?(?:\s*[-‐‑–·⋅]\s*|\s+)(?:{_DURATION}|time)|"
    rf"{_DURATION}|participants?|persons?|patients?|people|cases?|counts?|(?:visits?|events?)(?:\s+counts?)?)(?![A-Za-z])"
)
UNIT = re.compile(r"\s*(?:" + UNIT_TEXT + r")", re.I)
# The scale attaches to the number, regardless of any following punctuation or denominator.
# 百分点 and 百分比 denote units, not a factor of 100.
_FACTOR = rf"(?:(?!{_KILO_UNIT}|百分)[百千万亿])+"
MULTIPLIER = re.compile(rf"\s*({_FACTOR})")
RATE_MARKER = re.compile(r"[/／]|每|(?<![A-Za-z])per(?![A-Za-z])", re.I)
_BASE = r"(?:(?:\d+(?:,\d{3})*(?:\.\d+)?|\{\{number:[^{}]+\}\})" + rf"(?:\s*{_FACTOR})?|{_FACTOR})"
_DENOMINATOR = rf"(?:{RATE_MARKER.pattern})\s*(?:{_BASE}\s*)?(?P<scale>{UNIT_TEXT})?"
DENOMINATOR = re.compile(r"\s*" + _DENOMINATOR, re.I)
_RATE_PREFIX = re.compile(_DENOMINATOR + r"\s*$", re.I)


def rate_prefix(text: str, start: int) -> str:
    found = _RATE_PREFIX.search(text[max(start - 256, 0):start])
    return found[0] if found else ""


def quantity_suffix(text: str, end: int):
    multiplier = MULTIPLIER.match(text, end)
    offset = multiplier.end() if multiplier else end
    unit = UNIT.match(text, offset)
    return multiplier, unit, DENOMINATOR.match(text, unit.end() if unit else offset)


PROTECTED = re.compile(
    r"(?:[+＋−－-]\s*)?\{\{number:[^{}]+\}\}(?:\s*[%％‰‱])?"
    r"|\{\{cite:[^{}]+\}\}|\\cite\w*\{[^}]+\}|\[\d+(?:[,\s–-]+\d+)*\]"
    r"|10\.\d{4,9}/[-._;()/:A-Za-z0-9]+|PMID\s*:?\s*\d+"
    r"|(?:[<>≤≥=]=?\s*)?" + LITERAL.pattern + r"(?:\s*[%％‰‱])?",
    re.I,
)
LIMIT = r"limit(?:ed|s|ation|ations)?\b|uncertain|cannot|may\b|could\b|might\b|does not|did not|局限|限制|可能|尚不|无法|不能|未能|不足"
CAUSAL = r"\b(?:causes?|caused|causing|leads? to|prevents?|proves?|reduced the risk of)\b|导致|引起|证实了因果|降低了.{0,8}风险"
NEGATION = re.compile(r"(?:\b(?:not|never|cannot|no|without|unlikely to)\b|不能|不|无法|并非|未)[^,.;。；，]{0,32}$", re.I)
CITATION = re.compile(r"\{\{cite:|\\cite|\[\d|(?:19|20)\d{2}[a-z]?\)|等[（(]")


@dataclass(frozen=True)
class Paragraph:
    section: str
    heading: str
    line: int
    text: str

    @property
    def lead(self) -> str:
        if self.text.startswith("|"):
            return self.text.split("| ---", 1)[0].strip()[:120]
        return re.split(r"(?<=[。！？])|(?<=[.!?])\s+", self.text, maxsplit=1)[0].strip()

    def keys(self, kind: str) -> list[str]:
        return [key for tag, key in TOKEN.findall(self.text) if tag == kind]


def section_name(heading: str) -> str:
    label = re.sub(r"^(?:\d+(?:\.\d+)*[.、]?|[一二三四五六七八九十]+、)\s*", "", heading.strip())
    return next((key for key, pat in HEADINGS.items() if re.match(pat, label, re.I)), "other")


def paragraphs(text: str) -> list[Paragraph]:
    """Parse blank-line-delimited prose. Subheadings inherit their parent section."""
    result = []
    heading, section = "", "preamble"
    block: list[str] = []
    start = 0
    for i, line in enumerate([*text.splitlines(), ""], 1):
        match = HEADING.match(line)
        if not line.strip() or match:
            if block:
                result.append(Paragraph(section, heading, start, " ".join(block)))
                block = []
            if match:
                marks, heading = match.groups()
                role = section_name(heading)
                if len(marks) <= 2 or section == "preamble":
                    section = role
            continue
        if not block:
            start = i
        block.append(line.strip())
    return result


def _risk_direction_text(body: str, target: dict) -> str:
    """Read a literal reference-first RR sentence in the direction of its contrast."""
    contrast, reference = target.get("contrast"), target.get("reference")
    if target.get("measure") != "RR" or not isinstance(contrast, str) or not isinstance(reference, str):
        return body
    groups = re.split(r"\s+(?:versus|vs\.?)\s+|(?<=[\u3400-\u9fff])\s*vs\.?\s*(?=[\u3400-\u9fff])",
                      contrast.strip(), flags=re.I)
    if len(groups) != 2 or groups[1] != reference.strip() or groups[0] == groups[1]:
        return body
    if any(not re.fullmatch(r"[\w ()（）-]+", group) for group in groups):
        return body
    # Only a complete statement naming both groups. Keep other cues in the same
    # document and never rewrite the text shown to a reviewer.
    exposed, ref = map(re.escape, groups)
    sentence = re.compile(
        rf"{ref}\s*(?:的\s*)?风险\s*(高于|低于)\s*{exposed}(?:\s*(?:的\s*)?风险)?")
    # A single Markdown line break can precede a qualifier or continue a question.
    parts = re.split(r"([。！？!?]|\.(?=\s|$)|\n[^\S\n]*\n)", body.replace("\r\n", "\n"))
    for index in range(0, len(parts), 2):
        if index + 1 < len(parts) and parts[index + 1] in {"？", "?"}:
            continue
        match = sentence.fullmatch(parts[index].strip())
        if match:
            parts[index] = "低于" if match[1] == "高于" else "高于"
    return "".join(parts)


def estimate_conflicts(body, target, estimate):
    """Conservative screen for a single-estimate brief. Full prose needs a separate reviewer."""
    measure = target.get("measure")
    if not measure or estimate is None:
        return []
    names = {"OR": "odds ratio", "HR": "hazard ratio", "RR": "risk ratio", "PR": "prevalence ratio",
             "IRR": "incidence rate ratio", "RD": "risk difference", "MD": "mean difference"}
    errors = []
    for key, phrase in names.items():
        if key != measure and (re.search(r"\b" + key + r"\b", body)
                               or re.search(r"\b" + phrase + r"s?\b", body, re.I)):
            errors.append("Check effect measure against " + measure)
    if measure != "PROPORTION":
        direction_text = _risk_direction_text(body, target)
        null = 1 if measure in {"OR", "HR", "RR", "PR", "IRR"} else 0
        for direction, pattern in ((1, r"\b(?:higher|increased|greater)\b|升高|增加|高于"),
                                   (-1, r"\b(?:lower|decreased|smaller)\b|降低|减少|低于")):
            if (estimate - null) * direction <= 0 and re.search(pattern, direction_text, re.I):
                if re.search(pattern, re.sub(r"\b(?:lower|upper) confidence bound", "", direction_text, flags=re.I), re.I):
                    errors.append("Check direction and reference category against the bound estimate")
    return errors


# Local cues catch reassignment when the sequence of digits, units and citations stays identical.
_CONTEXT = re.compile(
    r"\b(?:adjusted|unadjusted|crude|baseline|follow.up|derivation|validation|holdout|origin|control|"
    r"treatment|female|male|women|men|weighted|unweighted|conditional|marginal|median|mean|incidence|"
    r"prevalence|causal|risk|odds|association|subgroup|overall|upper|lower|increase[ds]?|decrease[ds]?|"
    r"noninferior|significant|sensitive|specificity|sensitivity|observed (?=values|measurements|outcomes|records|data)|imputed|simulated|"
    r"confiden(?:ce|t)|prediction|credible|exploratory|confirmatory|only|not|may|could|might|cannot)\b"
    r"|(?<![A-Za-z])(?:mg/dL|mmol/L|mmHg|kg/m[²2]|mg|kg|g|ml|mm|cm|mL/min|percentage points?)(?![A-Za-z])"
    r"|(?-i:\b(?:CI|PI|SE|SD|RR|HR|OR|RD|PR|IRR)\b)"
    r"|未调整|调整后|调整前|基线|随访|来源(?:组|周期|队列)?|验证(?:组|周期|队列)?|留出|干预组|对照组|暴露组|"
    r"未暴露组|女性|男性|未加权|加权|中位数|均值|发生率|患病率|相关性?|关联|因果|亚组|总体|上限|下限|"
    r"上界|下界|上升|下降|增加|降低|升高|减少|高于|低于|百分点|显著|灵敏度|特异度|观察值|插补|模拟|"
    r"置信|预测区间|标准误|标准差|探索性|验证性|仅限|可能|尚未|不能|无法|不足|不支持|未见|不显著", re.I)
_CLAUSE = re.compile(r"[。；！？;!?，]|(?<!\d)[,.]|[,.](?!\d)")
RECHECK_CHANGES = {"protected_change", "context_change", "negation_change", "direction_change",
                   "group_change", "measure_change", "unit_change", "lost_qualification"}


def _locations(text):
    section = ""
    # Match once against full text so a sign/percent on a neighbouring line stays attached.
    hits = iter(PROTECTED.finditer(text))
    hit = next(hits, None)
    masked = PROTECTED.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), text)
    offset = 0
    for number, line in enumerate(text.split("\n"), 1):
        heading = HEADING.match(line.strip())
        if heading:
            section = section_name(heading[2])
            if section == "other":
                section = heading[2].strip().casefold()
        end = offset + len(line)
        if hit and hit.start() <= end:
            cuts = [m.start() for m in _CLAUSE.finditer(masked, offset, end)] + [end]
            start = offset
            for stop in cuts:
                if hit and hit.start() <= stop:
                    cues = tuple(m[0].casefold() for m in _CONTEXT.finditer(masked[start:stop]))
                    while hit and hit.start() <= stop:
                        yield hit[0], number, (section, cues)
                        hit = next(hits, None)
                start = stop + 1
        offset = end + 1


def _compare_text(original, text, flag):
    before, after = list(_locations(original)), list(_locations(text))
    pairs = SequenceMatcher(None, [x[0] for x in before], [x[0] for x in after], autojunk=False)
    end_line = max(1, len(text.splitlines()))
    for kind, a, b, c, d in pairs.get_opcodes():
        if kind == "equal":
            for left, right in zip(before[a:b], after[c:d], strict=True):
                if left[2] != right[2]:
                    flag("context_change", right[1], f"{right[0]} 在原文第 {left[1]} 行。所属章节或附近的人群、"
                         "效应量、单位、限定条件有变化，请按原始证据核对。")
        else:
            for offset in range(max(b-a, d-c)):
                old = before[a + offset][0] if a + offset < b else "∅"
                new = after[c + offset][0] if c + offset < d else "∅"
                at = after[min(c + offset, d)][1] if min(c + offset, d) < len(after) else end_line
                flag("protected_change", at, f"数字或引用由 {old} 变为 {new}。核对原文、方向与单位。")


def _numeric_units(text: str) -> list[str]:
    labels = []
    for hit in PROTECTED.finditer(text):
        if not (LITERAL.match(hit[0].lstrip("=<>≤≥ ")) or "{{number:" in hit[0]):
            continue
        # Keep an empty position too. Otherwise swapping units between equal values can disappear.
        multiplier, unit, denominator = quantity_suffix(text, hit.end())
        end = (unit or multiplier or hit).end()
        if denominator:
            end = denominator.end()
            if not denominator["scale"]:
                # Keep one unrecognized local label for comparison, without guessing its unit.
                local = re.match(r"[^\W\d_][\w·‐‑–-]*", text[end:end + 32])
                if local:
                    end += local.end()
        cue = rate_prefix(text, hit.start()) + text[hit.end():end]
        labels.append("".join(cue.casefold().split()))
    return labels if any(labels) else []


def diagnose(text: str, design: str, *, original: str | None = None) -> dict[str, Any]:
    if design not in DESIGNS:
        raise ValueError("Unknown manuscript design")
    if not text.strip():
        raise ValueError("Empty manuscript")
    parts = paragraphs(text)
    items = [p for p in parts if p.section != "references"]
    whole = len({p.section for p in items if p.section in MOVES}) >= 2
    issues: list[dict[str, Any]] = []

    def flag(code: str, line: int, advice: str) -> None:
        issues.append({"code": code, "line": line, "advice": advice})

    if original is not None:
        _compare_text(original, text, flag)
        # Detect a changed comparison even when every literal bound value survived.
        for code, pattern, advice in (
            ("negation_change", r"\b(?:not|no|never|without|neither)\b|未|并非|没有|不显著|无明显|不支持", "否定范围有变化，确认未颠倒研究判断。"),
            ("direction_change", r"\b(?:higher|lower|greater|less|more|fewer|above|below|increas\w*|decreas\w*|positive|negative)\b|高于|低于|上升|下降|增加|减少|升高|降低|正相关|负相关|[高低](?=\s*\d)", "核对方向、符号和原始比较。"),
            ("group_change", r"\b(?:group|arm|cohort)\s+[\w-]+|[\w-]+组|(?:compared (?:with|to)|versus|vs\.?)\s+\w+", "对照人群、分组和参照组是否改变。"),
            ("measure_change", r"\b(?:OR|RR|HR|RD|IRR|PR|odds ratio|risk ratio|hazard ratio)\b|比值比|风险比|风险差", "核对效应量，勿因同为比值而混用。"),
        ):
            if re.findall(pattern, original, re.I) != re.findall(pattern, text, re.I):
                flag(code, 0, advice)
        units = re.compile(r"(?<![A-Za-z])(?:mmHg|kg/m[²2]|mg/dL|mmol/L|mg|kg|percentage points?|percent|百分点)(?![A-Za-z])", re.I)
        if units.findall(original) != units.findall(text) or _numeric_units(original) != _numeric_units(text):
            flag("unit_change", 0, "单位或百分比表述发生变化，回查原始尺度和换算。")
        if re.search(LIMIT, original, re.I) and not re.search(LIMIT, text, re.I):
            flag("lost_qualification", 0, "原文中的不确定性提示已消失，逐句核对结论力度。")

        # Put edits to protected values first and more tentative contextual cues last.
        issues.sort(key=lambda row: {"protected_change": 0, "context_change": 2}.get(row["code"], 1))

    if design == DEFAULT_DESIGN:
        flag("design_scope", 0, DESIGNS[design]["methods"])
    present = {p.section for p in items}
    if whole:
        for section in (key for key in MOVES if key not in present):
            flag("missing_" + section, 0, MOVES[section])
    # Unbound legacy prose: flag literal discrepancies, including changed direction/precision.
    # Never infer semantic agreement from identical digits or block a draft on a lexical cue.
    def reported(p: Paragraph) -> set[str]:
        return {token.lstrip("= ").strip() for token in PROTECTED.findall(p.text)
                if not token.startswith(("[", "\\cite", "{{cite:", "PMID"))}

    body_values: set[str] = set().union(*(reported(p) for p in items if p.section in {"methods", "results"}))
    seen: dict[str, int] = {}
    outline = []
    for p in items:
        outline.append({"section": p.section, "line": p.line, "heading": p.heading, "lead": p.lead,
                        "numbers": p.keys("number"), "citations": p.keys("cite")})
        if p.section == "abstract" and "results" in present:
            novel = reported(p) - body_values
            if novel:
                flag("abstract_alignment", p.line, "方法或结果未原样出现 " + "、".join(sorted(novel))
                     + "。核对比较方向、分母、单位、舍入和是否遗漏正文依据。")
        if any(numeric_modifier(p.text, match) for match in TOKEN.finditer(p.text)):
            flag("numeric_modifier", p.line, "符号或百分号写在数字占位符之外，会改变显示含义。请在绑定中定义符号与格式。")
        lead = p.lead.casefold()
        # Repeated captions and table notes often keep supplements readable in isolation.
        if p.section != "supplement" and not p.text.startswith("|"):
            if lead in seen:
                flag("repeated_lead", p.line, f"与第 {seen[lead]} 行首句重复。检查两段能否合并或各自承担不同的论证任务。")
            seen[lead] = p.line
        if re.search(r"^(?:in recent years|it is (?:important|worth) (?:to note|noting)|近年来|众所周知|值得注意的是)", lead):
            flag("generic_opening", p.line, "直接写具体人群面临的判断、既有证据的分歧或结果。")
        if re.search(r"\b(?:groundbreaking|revolutionary|first ever|unprecedented)\b|填补.{0,12}空白|首次证实|开创性", p.text, re.I):
            flag("priority_claim", p.line, "对照最接近的工作，写出可核实的增量并交代检索范围。")
        if design != "simulation" and any(not NEGATION.search(p.text[:m.start()]) for m in re.finditer(CAUSAL, p.text, re.I)):
            flag("causal_language", p.line, "核对因果措辞的主语。若报告的是观察性结果，改写为特定人群中的关联。")
        if re.search(r"no (?:significant )?difference|not (?:statistically )?significant|无统计学意义|差异不显著", p.text, re.I):
            flag("null_interpretation", p.line, "报告差值与区间。对照有意义的差异范围，避免把未检出差异解释为等效。")
    for section in MOVES:
        group = [p for p in items if p.section == section]
        if not group:
            continue
        body = " ".join(p.text for p in group)
        line = group[0].line
        if section == "results":
            if not re.search(r"\b(?:CI|SE|MCSE|CrI)s?\b|interval|standard error|区间|标准误|蒙特卡洛误差", body, re.I):
                flag("uncertainty", line, "给主估计配上适用的不确定性，说明单位和分母。")
            if design == "simulation":
                if not re.search(r"MCSE|monte carlo (?:standard )?error|蒙特卡洛.{0,4}误差", body, re.I):
                    flag("mcse", line, "给主要性能指标及配对差报告相应的 Monte Carlo 误差。")
                if not re.search(r"fail|unsuccessful|nonconvergen|失败|未收敛", body, re.I):
                    flag("failures", line, "对账计划次数、已记录失败和缺失记录，明确分母。")
        if section == "methods" and design == "survey":
            for term, pattern in (("权重", r"weight|权重|加权"), ("层", r"strat|分层|层别"),
                                  ("初级抽样单元", r"\bPSUs?\b|primary sampling unit|cluster|初级抽样|整群")):
                if not re.search(pattern, body, re.I):
                    flag("survey_design", line, f"核对{term}的定义与处理，必要时补充亚总体及方差估计过程。")
        if section == "discussion":
            if not re.search(LIMIT, body, re.I):
                flag("scope", line, DESIGNS[design]["discussion"])
            if TOKEN.sub("", group[0].text).strip().casefold().startswith(("our study has", "本研究具有")):
                flag("answer_first", line, "讨论首段先回答引言末尾的问题，再解释局限。")
        if section in {"introduction", "discussion"} and not CITATION.search(body):
            flag("comparison_" + section, line, "核对最相近的研究，明确人群、目标量或设计差异如何影响可比性。")
    # Juxtapose the actual passages, without guessing their meaning from keyword overlap.
    passages = []
    for section, label, index in (("introduction", "引言末段", -1), ("results", "结果起段", 0),
                                  ("discussion", "讨论起段", 0), ("abstract", "摘要末段", -1)):
        group = [p for p in items if p.section == section]
        if group and whole:
            p = group[index]
            if section == "abstract":
                for block in group[:-1]:
                    if re.match(r"^(?:\*{0,2})(?:results?\b|findings\b|结果|研究结果)", block.text, re.I):
                        passages.append({"section": "abstract_result", "label": "摘要结果",
                                         "line": block.line, "text": block.text})
            passages.append({"section": section, "label": label, "line": p.line, "text": p.text})
    return {"design": design, "scientific_review_status": "UNVERIFIED", "outline": outline,
            "read_across": passages, "issues": issues}


def report_text(report: dict[str, Any]) -> str:
    lines = ["# 反向提纲与修订建议", "", "仅按文本线索定位。原文支持、研究结论和投稿条件均待独立核查。", "",
             "## 优先复核", ""]
    for issue in report["issues"]:
        where = f"第 {issue['line']} 行" if issue["line"] else "全文"
        lines.append(f"- {where} [{issue['code']}] {issue['advice']}")
    if not report["issues"]:
        lines.append("当前规则未提示异常。仍需通读段落间的推理。")
    if report["read_across"]:
        lines += ["", "## 问题与答案对读", "",
                  "按顺序核对目标人群、比较方向和结论力度。文中哪一项限制最可能改变摘要的结论？"]
        for entry in report["read_across"]:
            lines += ["", f"**{entry['label']} · L{entry['line']}**", "", entry["text"]]
    lines += ["", "## 按首句检查论证顺序", ""]
    for row in report["outline"]:
        lines.append(f"- L{row['line']} · {row['heading'] or '段落'} · {row['lead']}")
    return "\n".join(lines) + "\n"
