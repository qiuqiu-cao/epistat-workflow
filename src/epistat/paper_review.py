"""Evidence-first, local paper review. All annotations are declarations, never approvals."""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
import re

from . import writing_audit as audit
from .contracts import location_key


def template():
    return dict(claims=[], comparisons=[], mechanisms=[], replies=[], terms=[], preferred_words=None)


# Structured declarations keep unlike analyses apart and preserve raw text in the draft.
ROLES = ("primary", "secondary", "exploratory")
MOVES = ("introduction", "methods", "results", "abstract", "discussion", "conclusion")
DIRECTIONS = ("higher", "lower", "same", "uncertain", "untested")
SCHEMA = {
    "claims": {"id", "role", "at", "fields", "displays"},
    "comparisons": {"id", "claim", "identifier", "location", "relation", "difference", "falsifier"},
    "mechanisms": {"id", "claim", "line", "prediction", "rival", "observed", "test", "basis"},
    "replies": {"id", "action", "lines", "basis"},
    "terms": {"id", "preferred", "variant"},
}
ID = re.compile(r"[A-Za-z0-9_-]{1,50}")


def _text(s):
    return isinstance(s, str) and len(s) <= 1200 and not re.search(r"[\x00-\x1f\x7f\u2028\u2029]", s)


def _require(condition, message):
    if not condition:
        raise ValueError("Review notes: " + message)


def _location(index, n, part=None):
    _require(type(n) is int and n in index and (not part or index[n].section == part),
             "anchor must be the starting line of a paragraph in the matching section")


def validate(raw, blocks, notes):
    _require(isinstance(raw, dict) and not raw.keys() - template().keys(), "unknown review field")
    data = {**template(), **raw}
    index = {p.line: p for p in blocks}
    preferred = data["preferred_words"]
    journal = notes["journal"]
    if preferred is not None:
        _require(type(preferred) is int and preferred > 0 and journal["unit"] == "words"
                 and preferred <= journal["abstract_limit"], "preferred words must not exceed the word limit")
    known = set()
    for group, fields in SCHEMA.items():
        rows = data[group]
        _require(isinstance(rows, list), "expected list")
        ids = set()
        for r in rows:
            _require(isinstance(r, dict) and r.keys() == fields, "missing or unknown field in " + group)
            _require(all(_text(r[k]) for k in fields - {"at", "fields", "displays", "lines", "line"}),
                     "invalid annotation text")
            _require(ID.fullmatch(r["id"]) and r["id"] not in ids, "duplicate or invalid ID")
            ids.add(r["id"])
            if "claim" in fields:
                _require(r["claim"] in known, "unknown claim")
            if group == "claims":
                known.add(r["id"])
                _require(r["role"] in ROLES and isinstance(r["at"], dict)
                         and r["at"] and not r["at"].keys() - set(MOVES), "invalid claim links")
                for section, n in r["at"].items():
                    _location(index, n, section)
                for k in ("fields", "displays"):
                    items = r[k]
                    _require(isinstance(items, list) and all(_text(s) and s.strip() for s in items)
                             and len(set(items)) == len(items), "invalid source list")
                _require(len(r["fields"]) in (0, 3), "expected point, lower and upper field keys")
            elif group == "comparisons":
                _require(r["relation"] in ("answered", "validation", "increment", "unresolved"),
                         "unknown comparison")
            elif group == "mechanisms":
                _location(index, r["line"], "discussion")
                _require(all(r[k] in DIRECTIONS for k in ("prediction", "rival", "observed")),
                         "unrecognized prediction")
            elif group == "replies":
                _require(r["id"] in {x["id"] for x in notes["concerns"]}
                         and r["action"] in ("change", "defend", "defer"), "unbound reply")
                _require(isinstance(r["lines"], list), "reply lines must be a list")
                for n in r["lines"]:
                    _location(index, n)
            else:
                _require(r["preferred"].strip() and r["variant"].strip()
                         and r["preferred"].casefold() != r["variant"].casefold(), "invalid term pair")
    return data


# Only explicit, contiguous estimates in one scale. No SE conversion or reconstructed numbers.
_NUM = r"[+−-]?(?:[0-9]{1,10}(?:\.[0-9]{1,10})?|\.[0-9]{1,10})"
_INTERVAL = re.compile(
    rf"(?<![A-Za-z])(?P<measure>a?OR|a?RR|a?HR|PR|IRR|RD|MD|SMD|β|风险比|比值比|风险差|均数差|"
    rf"risk ratio|relative risk|odds ratio|hazard ratio|incidence rate ratio|risk difference|mean difference)"
    rf"(?![A-Za-z])\s*(?:[=：:]|为|was)?\s*(?P<point>{_NUM})"
    rf"[\s,，;；(（\[]*(?P<level>[0-9]{{1,2}}(?:\.[0-9]+)?)\s*[%％]\s*(?:CI|置信区间)"
    rf"[\s：:=\[(（]*(?P<low>{_NUM})\s*(?:to|至|~|～|,|，|–|—|-)\s*(?P<high>{_NUM})"
    rf"(?![0-9%％]|[.][0-9]|[eE][+-]?[0-9])", re.I)
_ZERO = {"rd", "md", "smd", "β", "风险差", "均数差"}
_PRIORITY = re.compile(r"\b(?:the first (?:study|analysis|evidence)|first ever|unprecedented)\b|首次|首个|填补.{0,8}空白", re.I)
_STRONG = re.compile(r"(?<!不)(?<!未)显著(?:升高|下降|增加|降低|高于|低于)|(?<!无)有统计学意义|"
                     r"(?<!not )(?<!non-)\bsignificantly (?:higher|lower|increased|decreased)|"
                     r"(?<!not )\bstatistically significant\b", re.I)
_EQUIVALENT = re.compile(r"(?:因此|故|说明|表明|证明|证实).{0,6}(?:等效|完全相同|没有影响|无效应)|"
                         r"\b(?:are|were|therefore|demonstrat(?:ed|es?)) (?:equivalent|equivalence|no effect)\b", re.I)
_MECHANISM = re.compile(r"(?<!未)(?<!不)(?:证实|证明|揭示).{0,10}机制|"
                        r"(?<!not )\b(?:confirms?|proves?|establishes?) (?:a |the )?mechanism\b", re.I)


_NEGATE = re.compile(
    r"(?:尚无|不能|无法|未能|未发现|未见|不足以|不支持|未观察到|未达到|未显示|并非|并无|不是|未|无|没有|不(?!良|同))"
    r"[^。！？；，、,;]{0,7}$|\b(?:no|neither|not|never|without|failed to|cannot|did not|does not)\b"
    r"(?:\s+[a-z]+){0,3}\s*$", re.I)


def _positive(pattern, text):
    for hit in pattern.finditer(text):
        if _NEGATE.search(text[max(0, hit.start() - 42):hit.start()]):
            continue
        if pattern is _EQUIVALENT and re.search(r"不能|不足以|尚未|不支持|并非|无法|不等效", hit[0]):
            continue
        return True
    return False


_BORDERLINE = re.compile(
    r"接近(?:统计学)?显著|边缘显著|趋于显著|呈显著趋势|"
    r"\b(?:marginally significant|approach(?:es|ed|ing) (?:statistical )?significance|"
    r"trend (?:toward|towards) (?:statistical )?significance)\b", re.I)
_GROUP_MODIFIER = re.compile(
    r"\b(?:higher|lower|increased|decreased|elevated|reduced|greater|smaller)"
    r"(?:[\s-]+(?!(?:in|for|among|than|with|of|versus|vs|across|within|from|to|by)\b)[a-z]+){0,3}"
    r"[\s-]+(?:groups?|arms?|strata|stratum|cohorts?|"
    r"categories|category|tertiles?|quartiles?|quintiles?|deciles?|subgroups?)\b", re.I)
_UP = re.compile(r"\b(?:higher|increased|elevated|greater)\b|升高|增加|高于|上升", re.I)
_DOWN = re.compile(r"\b(?:lower|decreased|reduced|smaller)\b|降低|减少|低于|下降", re.I)
_REVERSE = re.compile(r"反向|对照组|参照组|参考组|倒数|互换|反过来|逆向|"
                      r"\b(?:reciprocal|reverse[d]?|reference|comparator|control group|inverse)\b", re.I)
_REFERENCE_OBJECT = re.compile(
    r"(?:与|和|比|相对(?:于)?|相较(?:于)?|相比(?:于)?|较|以|高于|低于)\s*(?:对照|参照|参考)组(?:相?比|为参照)?"
    r"|\b(?:compared (?:with|to)|relative to|versus|vs\.?|than|against)\s+(?:the )?"
    r"(?:control|comparator|reference)(?: group| arm)?\b", re.I)
_ALIASES = {"比值比": "or", "风险差": "rd", "均数差": "md", "risk ratio": "rr", "relative risk": "rr",
            "odds ratio": "or", "hazard ratio": "hr", "incidence rate ratio": "irr",
            "risk difference": "rd", "mean difference": "md"}


def evidence_flags(text, checks):
    lines = text.split("\n")
    result = []
    for row in checks:
        if row["check"] in ("check_context", "check_source_passage"):
            continue
        item = dict(line=row["line"], check=row["check"])
        n, col = row["line"], row.get("column", 0)
        if row["check"] in {"untraced", "ambiguous", "unit_conflict"} and col and 0 < n <= len(lines):
            # Only demote the exact span of a confidence level, never another percent on the same line.
            if any(match.start("level") == col - 1 for match in _INTERVAL.finditer(lines[n-1])):
                item["role"] = "confidence_level"
        result.append(item)
    return result


def _number(s):
    return Decimal(s.replace("−", "-"))


def _intervals(blocks, add):
    found = defaultdict(list)
    for p in blocks:
        if p.section not in ("results", "discussion", "abstract", "conclusion"):
            continue
        clauses = re.split(r"[。!?！？；;]|\.\s+", p.text)
        for clause in clauses:
            matches = list(_INTERVAL.finditer(clause))
            if len(matches) > 1:
                add("ambiguous_effect", p.line)
            for match in matches:
                term = match["measure"].casefold()
                term = _ALIASES.get(term, term)
                point, low, high = (_number(match[k]) for k in ("point", "low", "high"))
                null = Decimal(int(term not in _ZERO))
                state = ("invalid" if low > high or (null and min(point, low, high) < 0)
                         or _number(match["level"]) <= 0 else
                         "includes_null" if low <= null <= high else "above" if low > null else "below")
                found[p.line].append((term, _number(match["level"]), point, low, high, state))
                if state == "invalid":
                    add("interval_order", p.line)
                elif not low <= point <= high:
                    add("point_outside", p.line)
                elif len(matches) == 1:
                    # Reversing the contrast may flip direction, never whether its CI covers the null.
                    outcome = _GROUP_MODIFIER.sub("group", clause)
                    if state == "includes_null" and _positive(_STRONG, outcome):
                        add("precision_conflict", p.line)
                    if not _REVERSE.search(_REFERENCE_OBJECT.sub(" ", clause)):
                        rising, falling = _positive(_UP, outcome), _positive(_DOWN, outcome)
                        if rising != falling and ((point < null and rising) or (point > null and falling)):
                            add("direction_conflict", p.line)
        if _positive(_BORDERLINE, p.text):
            add("borderline_language", p.line)
        if _positive(_EQUIVALENT, p.text):
            add("equivalence", p.line)
        if _positive(_MECHANISM, p.text):
            add("mechanism_assertion", p.line)
        if _positive(_PRIORITY, p.text):
            add("priority_check", p.line)
    return found


# Severity is triage, not a decision by an editor. Only fixed prompts may leave the report.
RULES = {
    "borderline_language": (2, "statistics", "措辞可能夸大接近阈值的结果。", "核对效应量、区间、预设判据与实际意义，区分正式趋势检验。"),
    "source_disagreement": (1, "editor", "同一文献位置对同一贡献有相冲突的判断。", "回到原文区分人群、终点和估计目标，独立复核后再决定贡献。"),
    "direction_conflict": (1, "statistics", "点估计相对于无效值的方向与文字可能相反。", "核对参照组、编码和原始方向，反向表述时需说明转换。"),
    "confidence_level": (2, "statistics", "区间的置信水平需核对。", "回查原方案和区间计算设定，区分置信水平和实测比例。"),
    "field_context": (1, "statistics", "绑定字段涉及不同分析或与效应尺度不兼容的单位。", "按同一次分析、同一样本及原始尺度重新核对三个字段。"),
    "scale_alias": (2, "statistics", "中英文效应量名称可能存在歧义。", "核对定义、时间尺度与模型，确认风险比指相对风险还是瞬时风险比。"),
    "not_tested": (2, "methods", "区分两种机制的比较尚未检验。", "仅保留预测，说明未来需要哪一项观测。"),
    "inconclusive": (2, "methods", "已有观察，精度或方向仍不足以区分解释。", "列出区间与仍未排除的解释，不能据此排除任一机制。"),
    "interval_order": (1, "statistics", "区间顺序或比值范围异常，可能抄错结果。", "核对原始尺度、上下限和表头，重查摘要与图。"),
    "point_outside": (2, "statistics", "点估计在所列区间外。", "核对计算方法、偏倚校正与抄录，不能直接认定算错。"),
    "precision_conflict": (1, "statistics", "显著性表述与包含无效值的区间可能冲突。", "核实检验对象、置信水平、单双侧与舍入前界限。"),
    "equivalence": (2, "statistics", "未检出差异可能被读作等效。", "找出事前等效界值和相应区间依据。信息不足时保留不确定性。"),
    "mechanism_assertion": (2, "methods", "机制断言可能超出设计。", "核对机制测量、时间顺序及对其他解释的排除。"),
    "priority_check": (2, "editor", "首创判断需要直接检索依据。", "对照最近反例、检索日期和适用范围，保留不支持创新的研究。"),
    "no_main": (2, "editor", "尚未定位主张，主次结果可能互换。", "从预设目标找出主比较，无法确认就说明缺口。"),
    "broken_path": (2, "editor", "主张的章节依据有缺口。", "核对研究问题、方法、主结果、摘要和讨论的对应位置。"),
    "claim_drift": (1, "statistics", "同一主张的估计尺度、置信水平或数值可能变了。", "回查同一模型、时间点、单位及未舍入结果，区分不同分析。"),
    "ambiguous_effect": (2, "statistics", "一段内不能唯一识别所指的效应与区间。", "指明目标比较的字段和原始表格位置，人工核对各值。"),
    "rounding_review": (2, "statistics", "同一主张的数字可能仅有显示精度差别。", "用未舍入结果核对两处格式和区间边界。"),
    "source_missing": (2, "statistics", "当前交接证据未覆盖这一估计。", "从核过的运行定位点估计、区间与分母，未核实前不采纳。"),
    "source_conflict": (1, "statistics", "所绑定的三个结果字段不能支持稿中同尺度数字。", "逐字段复算，核查分母、模型、缩放和舍入。不可手填或覆盖留存结果。"),
    "figure_gap": (2, "editor", "图表与主结果的联系无法追溯。", "逐图注明支持哪项判断、比较和原始结果位置，再回查图注。"),
    "exploratory_lead": (2, "epidemiology", "事后探索已进入摘要或结论。", "核对是否清楚标为探索，与预设结果分开。"),
    "comparison_gap": (2, "editor", "缺可回查的最近工作或增量判据。", "按相同目标查原文位置、数据条件与可证伪差异。元数据不能证明增量。"),
    "already_answered": (2, "editor", "存在已有解答或仅属验证的竞争研究。", "先解释已有工作能回答什么，再判断是否还有独立价值。"),
    "redundant_priority": (1, "editor", "首创措辞与登记的已有答案冲突。", "核对原文及相同条件下的增量。若无增量，撤回相应首创主张。"),
    "no_discrimination": (2, "methods", "两种解释给出相同预测，当前检验不能区分。", "寻找预测不同的观察，或明确两者仍可能成立。"),
    "counterprediction": (1, "skeptic", "登记的观察与主解释预测不符。", "先核对方向与证据，保留反例并重审摘要、讨论和结论。"),
    "no_test": (2, "methods", "缺少区分解释的有效观测。", "区分未检验、证据不足和反证。指出哪条记录有判别力。"),
    "bias_scope": (2, "epidemiology", "讨论缺偏倚影响或不能外推的范围。", "说明最可能改变决定的偏倚、方向与量级，未知则标明。"),
    "lost_claim": (1, "skeptic", "前稿的主张可能消失或被降为次要。", "对照预设方案说明删改原因，保留不利结果及编号。"),
    "reply_gap": (2, "skeptic", "原意见缺少可回查的处理依据。", "按原编号注明修改位置或保留原判断的证据，不能用已修改代替。"),
    "unchanged_reply": (2, "skeptic", "标为已修改的位置仍是原段文字。", "核对实际改动和上下文，若决定保留则说明理由。"),
    "term_variant": (3, "editor", "出现了声明需核对的术语变体。", "核对两个术语是否确实指同一对象，保留有意义的专业区分。"),
    "journal_hard": (2, "editor", "摘要初计超过期刊声明的上限。", "核实期刊计数口径后精简重复信息，保留分母、精度和限制。"),
    "journal_soft": (3, "editor", "摘要超过建议长度，未超过硬上限。", "先核实推荐长度是否适用于当前稿型，再处理重复背景。"),
    "journal_structure": (3, "editor", "摘要可能缺段、顺序不同、段落重复或为空。", "对照声明的栏目逐项核实标题、次序与实际内容。"),
    "readback": (1, "statistics", "存在需追溯的结果或文献标记。", "回查相应位置的原始输入、结果字段和引文原文，确认适用范围。"),
    "scope": (1, "epidemiology", "章节间比较方向或估计目标可能不一致。", "核对分母、纳入标准与参照组，区分预设与事后分析。"),
    "rewrite": (1, "skeptic", "回稿改动了可能改变判断的内容。", "与原位置逐项复核数字、方向、限制及引文归属。"),
    "origin_conflict": (2, "editor", "同一段落有相互冲突的来源声明。", "保留工具记录，交由作者核对，不得计为确认的原创。"),
}


def _align(row, intervals, facts, diagrams, add):
    positions = row["at"]
    claim = row["id"]
    main = row["role"] == "primary"
    target = positions.get("results", next(iter(positions.values())))
    if main and not set(MOVES[:-1]) <= positions.keys():
        add("broken_path", target, claim)
    if row["role"] == "exploratory" and ("abstract" in positions or "conclusion" in positions):
        add("exploratory_lead", positions.get("abstract", positions.get("conclusion")), claim)
    for code in row["displays"]:
        display = diagrams.get(code)
        if (not display or not display["claim"] or display["reference"] != "field_found_check_context"
                or (row["fields"] and display["source"] not in row["fields"])):
            add("figure_gap", target, claim)
    effects = intervals.get(positions.get("results"), [])
    if len(effects) != 1:
        add("ambiguous_effect", target, claim)
    for section in ("abstract", "discussion", "conclusion"):
        n = positions.get(section)
        other = intervals.get(n, [])
        if len(other) > 1:
            add("ambiguous_effect", n, claim)
        elif len(other) == len(effects) == 1 and effects != other:
            a, b = effects[0], other[0]
            ambiguous_scale = {a[0], b[0]} in ({"风险比", "rr"}, {"风险比", "hr"})
            if ambiguous_scale and a[1:] == b[1:]:
                add("scale_alias", n, claim, target)
                continue
            close = a[:2] == b[:2] and a[-1] == b[-1] and all(
                abs(x - y) <= Decimal("0.5").scaleb(max(x.as_tuple().exponent, y.as_tuple().exponent))
                for x, y in zip(a[2:5], b[2:5]))
            add("rounding_review" if close else "claim_drift", n, claim, target)
    keys = row["fields"]
    if not keys or not all(k in facts for k in keys):
        add("source_missing", target, claim)
    else:
        meta = [facts[k] for k in keys]
        cases = [f.get("case") for f in meta]
        units = [str(f.get("unit", "")).strip().casefold() for f in meta]
        scale = effects[0][0] if len(effects) == 1 else None
        if not all(isinstance(c, str) and c.strip() for c in cases) or not all("unit" in f for f in meta):
            add("source_missing", target, claim)
        if (len({c for c in cases if isinstance(c, str) and c}) > 1
                or any(c and not k.startswith(str(c) + ".") for c, k in zip(cases, keys))
                or len(set(units) - {""}) > 1
                or (scale and scale not in _ZERO and any(u not in {"", "ratio", "1", "unitless",
                                                               "dimensionless", scale} for u in units))):
            add("field_context", target, claim)
        if len(effects) != 1:
            return
        for key, number in zip(keys, effects[0][2:5]):
            raw = facts[key].get("value")
            if type(raw) not in (int, float) or not Decimal(str(raw)).is_finite():
                add("source_missing", target, claim)
                break
            # Half of a unit in the last printed place. Rounding is a triage tolerance only.
            if abs(Decimal(str(raw)) - number) > Decimal("0.5").scaleb(number.as_tuple().exponent):
                add("source_conflict", target, claim)
                break


def evidence_first(data, *, disputes=False):
    """Local extraction order. Withhold the author's direction, interpretation and prior verdict."""
    checks = []
    for claim in data["claims"]:
        if claim["role"] != "primary":
            continue
        seen, sources = {}, []
        for c in data["comparisons"]:
            if c["claim"] != claim["id"]:
                continue
            source = (re.sub(r"\s+", "", c["identifier"]).casefold(),
                      location_key(c["location"]))
            if source not in seen:
                sources.append(dict(identifier=c["identifier"], location=c["location"]))
            seen.setdefault(source, set()).add(c["relation"])
        if disputes:
            if any("increment" in labels and labels & {"answered", "validation"} for labels in seen.values()):
                checks.append(claim["id"])
            continue
        checks.append(dict(claim=claim["id"], methods_line=claim["at"].get("methods"),
                           exhibits=list(claim["displays"]), field_keys=list(claim["fields"]),
                           source_locations=sources,
                           stage="extract_before_reading_conclusions", approval="none"))
    return checks


def _challenge(data, index, arguments, add):
    disputed = set(evidence_first(data, disputes=True))
    for row in data["claims"]:
        key, pos = row["id"], row["at"]
        intro = pos.get("introduction", 0)
        if key in disputed:
            add("source_disagreement", intro, key)
        comps = [c for c in data["comparisons"] if c["claim"] == key]
        if not comps and row["role"] == "primary":
            add("comparison_gap", intro, key)
        for c in comps:
            valid = re.fullmatch(r"(?:10\.\d{4,9}/\S+|PMID:\s*[1-9][0-9]*)", c["identifier"], re.I)
            if (not valid or not c["location"].strip() or not c["difference"].strip()
                    or c["relation"] == "unresolved" or not c["falsifier"].strip()):
                add("comparison_gap", intro, key)
            if c["relation"] in ("answered", "validation"):
                add("already_answered", intro, key)
                for part in ("introduction", "abstract", "discussion", "conclusion"):
                    if part in pos and _positive(_PRIORITY, index[pos[part]].text):
                        add("redundant_priority", pos[part], key)
        discussion = pos.get("discussion")
        if discussion and (not arguments["bias"].strip() or not arguments["limit"].strip()):
            add("bias_scope", discussion, key)
        checks = [m for m in data["mechanisms"] if m["claim"] == key]
        if discussion and not checks and _positive(_MECHANISM, index[discussion].text):
            add("no_test", discussion, key)
        for m in checks:
            a, b, obs = m["prediction"], m["rival"], m["observed"]
            if obs == "untested":
                add("not_tested", m["line"], key)
            elif obs == "uncertain":
                add("inconclusive", m["line"], key)
            if not m["test"].strip() or {a, b} & {"untested", "uncertain"}:
                add("no_test", m["line"], key)
            elif a == b:
                add("no_discrimination", m["line"], key)
            if obs in {"untested", "uncertain"} or not m["basis"].strip():
                add("no_test", m["line"], key)
            elif m["test"].strip() and not {a, b} & {"untested", "uncertain"} and a != obs:
                add("counterprediction", m["line"], key)


def _structure(text, labels):
    """Read structured abstract labels only at line starts, also in level 3+ subheadings."""
    expected = [s.strip().casefold() for s in labels]
    if not expected:
        return [], []
    found = []
    active = False
    for n, line in enumerate(text.splitlines(), 1):
        heading = audit.HEADING.match(line)
        if heading and (len(heading[1]) <= 2 or not active):
            active = audit.section_name(heading[2]) == "abstract"
            continue
        if not active or not line.strip() or line.strip().startswith("|"):
            continue
        plain = (heading[2] if heading else line).strip().replace("**", "")
        parts = re.split("[:：]", plain, maxsplit=1)
        name = parts[0].strip().casefold()
        if name in expected:
            found.append(dict(label=name, line=n, content=bool(len(parts) == 2 and parts[1].strip())))
        elif found:
            found[-1]["content"] = True
    seen = [row["label"] for row in found]
    problems = []
    for name in expected:
        if name not in seen:
            problems.append("缺少标签 " + name)
        if seen.count(name) > 1:
            problems.append("重复标签 " + name)
    if any(not row["content"] for row in found):
        problems.append("存在空栏目")
    if seen != sorted(seen, key=expected.index):
        problems.append("栏目次序与声明不同")
    return found, problems


def journal_checks(text, report, data, add):
    profile = report["profile"]
    found, problems = _structure(text, profile["headings"])
    report.update(labels=found, preferred_words=data["preferred_words"], length="not_assessed")
    if problems:
        report["warnings"].extend(problems)
        add("journal_structure", found[0]["line"] if found else 0)
    n = report["count"]
    if n is None:
        return
    if n > profile["abstract_limit"]:
        report["length"] = "over_limit"
        add("journal_hard", 0)
    elif data["preferred_words"] and n > data["preferred_words"]:
        report["length"] = "over_preference"
        add("journal_soft", 0)
    else:
        report["length"] = "within_declared_length_only"


SPAN_WIDTH = 16


def _at_risk_paragraphs(prior_blocks, baseline):
    for p, row in zip(prior_blocks, baseline["blocks"], strict=True):
        known = {row["origin"], row["declared"], *row["prior_matches"]}
        if row.get("retained") or known.intersection({"mixed", "generated"}):
            yield p


def reflow_alerts(blocks, prior_blocks, baseline):
    """Find retained spans including split and partially deleted sentences. Never assign authorship."""
    if not baseline:
        return []
    # Keep this transient index in memory only. Do not put prose fragments in the history.
    width = SPAN_WIDTH
    windows = {}
    for p in _at_risk_paragraphs(prior_blocks, baseline):
        body = re.sub(r"\s+", "", p.text)
        for i in range(len(body) - width + 1):
            windows.setdefault(body[i:i+width], p.line)
    if not windows:
        return []
    lines = []
    pieces = []
    for p in blocks:
        part = re.sub(r"\s+", "", p.text)
        lines.extend([p.line] * len(part))
        pieces.append(part)
    merged = "".join(pieces)
    results = set()
    for pos in range(len(merged) - width + 1):
        old_line = windows.get(merged[pos:pos+width])
        if old_line:
            results.update((old_line, n) for n in lines[pos:pos+width])
    return [dict(original=was, current=now) for was, now in sorted(results)]


def origin_review(origins, prior, gaps):
    sections = {}
    for b in origins["blocks"]:
        group = sections.setdefault(b["section"], dict.fromkeys(origins["counts"], 0))
        group[b["origin"]] += b["characters"]
    result = dict(sections=sections, status="no_pair", generated_removed_or_changed=[],
                  generated_new_or_changed=[], coverage="按声明统计。辅助和混合不能折算成 AI 生成量。")
    if not prior:
        return result
    # One-to-one multiset matching. A removed paragraph need not have been rewritten by its author.
    for key, left, right in (("generated_removed_or_changed", prior, origins),
                             ("generated_new_or_changed", origins, prior)):
        available = Counter(p["id"].split("-", 1)[1] for p in right["blocks"])
        for p in left["blocks"]:
            h = p["id"].split("-", 1)[1]
            if available[h]:
                available[h] -= 1
            elif p["origin"] == "generated":
                result[key].append(p["line"])
    result["status"] = ("incomplete" if gaps or any(
        not row["characters"] or row["counts"]["mixed"] or row["counts"]["unknown"] for row in (origins, prior))
        else "counts_only")
    return result


def _followup(data, old_data, notes, old_blocks, index, add):
    primary = {c["id"] for c in data["claims"] if c["role"] == "primary"}
    earlier = {row["id"] for row in old_data["claims"] if row["role"] == "primary"}
    earlier.update(notes["history"].get("primary_claims", []))
    for key in sorted(earlier - primary):
        add("lost_claim", 0, key)
    replies = {r["id"]: r for r in data["replies"]}
    old_text = {p.text for p in old_blocks}
    checks = []
    for item in notes["concerns"]:
        key = item["id"]
        r = replies.get(key)
        lines = r["lines"] if r else []
        line = lines[0] if lines else 0
        state = "unresolved"
        unchanged = [n for n in lines if index[n].text in old_text] if r and r["action"] == "change" else []
        if (not r or not item["response"] or not r["basis"].strip() or r["action"] == "defer"
                or (r["action"] == "change" and (not lines or not old_text))):
            add("reply_gap", line, key)
        elif unchanged:
            state = "unchanged_text" if len(unchanged) == len(lines) else "partial_change"
            for n in unchanged:
                add("unchanged_reply", n, key)
        else:
            state = "check_change" if r["action"] == "change" else "check_defence"
        checks.append(dict(id=key, lines=lines, unchanged_lines=unchanged, status=state, approval="UNVERIFIED"))
    return checks


def evaluate(text, blocks, notes, old_blocks, previous, facts, displays, flags, issues, journal, origins):
    data = notes.get("review", template())
    old_data = (previous or {}).get("review", template())
    index = {p.line: p for p in blocks}
    findings = {}

    def add(code, line, key="", other=None):
        tier, lens, reason, check = RULES[code]
        findings[(code, line, key, other)] = dict(code=code, line=line, linked_line=other,
                                                item=key, priority=tier, lens=lens,
                                                reason=reason, criterion=check)

    intervals = _intervals(blocks, add)
    for row in issues:
        if row["code"] in ("scope_mismatch", "contrast_reversal"):
            add("scope", row["line"], other=row["other_line"])
        if row["code"] in audit.RECHECK_CHANGES:
            add("rewrite", row["line"])
    for flag in flags:
        add(flag.get("role", "readback"), flag["line"])
    for b in origins["blocks"]:
        if b["conflict"]:
            add("origin_conflict", b["line"])
    if len({b.section for b in blocks if b.section in MOVES}) > 1 and not any(
            c["role"] == "primary" for c in data["claims"]):
        add("no_main", 0)
    for row in data["claims"]:
        _align(row, intervals, facts, {d["id"]: d for d in displays}, add)
    _challenge(data, index, notes["argument"], add)
    for term in data["terms"]:
        needle = term["variant"].strip()
        escaped = re.escape(needle)
        if needle.isascii():
            escaped = r"(?<![a-z0-9])" + escaped + r"(?![a-z0-9])"
        for p in blocks:
            if re.search(escaped, p.text, re.I):
                add("term_variant", p.line, term["id"])
    journal_checks(text, journal, data, add)
    responses = _followup(data, old_data, notes, old_blocks, index, add)
    rank = sorted(findings.values(), key=lambda x: (x["priority"], x["code"] in {"rewrite", "readback"},
                                                     x["line"] or 10**9))
    # Keep generic alerts in the full list without displacing a specific counterexample.
    top, seen = [], set()
    for item in rank:
        if item["code"] in seen or len(top) == 3:
            continue
        if item["code"] in {"rewrite", "readback"} and any(
                item["line"] and item["line"] in (x["line"], x["linked_line"]) for x in top):
            continue
        top.append(item)
        seen.add(item["code"])
    return dict(annotations=data, actions=rank, first=top, replies=responses, evidence_first=evidence_first(data),
                interval_lines=sorted(intervals), status="independent_review_required",
                novelty="UNVERIFIED", journal="UNVERIFIED", no_signoff=True)


def questions(review):
    lines = []
    for item in review["first"]:
        where = f"第 {item['line']} 行" if item["line"] else "全文"
        if item["linked_line"]:
            where += f"与第 {item['linked_line']} 行"
        lines.append(where + "　" + item["reason"] + "哪项原始依据能解决这个问题？" + RULES[item["code"]][3])
    return "\n".join(lines)


def summary(review, source_report):
    output = ["", "## 优先核查的决定", "",
              "按可能改变结论、需补证据和表达规范排序。这里列出复核任务，不代表专家已判定论文质量。"]
    if not review["first"]:
        output.append("- 没有可自动定位的主要信号。仍需独立阅读原文、图表和统计依据。")
    places = {1: "可能改变结论", 2: "须补核", 3: "表达与格式"}
    for item in review["first"]:
        at = f"第 {item['line']} 行" if item["line"] else "全文"
        if item["linked_line"]:
            at += f"与第 {item['linked_line']} 行"
        label = ("　" + item["item"]) if item["item"] else ""
        output.append(f"- {places[item['priority']]}{label}　{at}　{item['reason']}{item['criterion']}")
    if review["evidence_first"]:
        output += ["", "## 独立提取与复判", "",
                   "初读只给复核者方案、原始依据和定位清单。先记录人群、分母、方向、结果区间和可能推翻判断的偏倚，再打开作者结论。",
                   "回查最近研究已回答的部分。若去掉新样本或方法标签，仍有哪项实际决策会改变？"]
        for item in review["evidence_first"]:
            at = item["methods_line"] or "待定位"
            output.append(f"- {item['claim']}　方法行 {at}，待回查的文献位置 {len(item['source_locations'])} 处。")
    output += ["", "## 逐项复查依据", ""]
    for item in review["actions"]:
        if item in review["first"]:
            continue
        where = f"第 {item['line']} 行" if item["line"] else "全文"
        if item["linked_line"]:
            where += f"及第 {item['linked_line']} 行"
        label = (item["item"] + "　") if item["item"] else ""
        output.append(f"- {label}{where}　{item['reason']}{item['criterion']}")
    for term in review["annotations"]["terms"]:
        output.append(f"- {term['id']}　核对“{term['variant']}”与“{term['preferred']}”的含义。")
    for claim in review["annotations"]["claims"]:
        anchors = "、".join(f"{part} 第 {n} 行" for part, n in claim["at"].items())
        output.append(f"- {claim['id']}　{claim['role']}　{anchors}")
    for row in review["replies"]:
        output.append(f"- 原意见 {row['id']}　{row['status']}　须由独立复核者按原条件核销。")
    for pair in source_report["reflow_alerts"]:
        output.append(f"- 请作者核对原稿第 {pair['original']} 行与本稿第 {pair['current']} 行的相同文字。"
                      "拆段、合段或空白变动不能证明来源发生变化。")
    for part, c in source_report["sections"].items():
        output.append(f"- {part}　作者 {c['author']}，辅助 {c['assisted']}，AI 起草 {c['generated']}，"
                      f"混合 {c['mixed']}，未知 {c['unknown']}。按非空白字符计。")
    for label, key in (("原稿中删去或改变", "generated_removed_or_changed"),
                       ("本稿中新增或改变", "generated_new_or_changed")):
        if source_report[key]:
            output.append(f"- {label}的已声明 AI 起草段落起始行 " + "、".join(map(str, source_report[key]))
                          + "。删除或改动不能证明已经由作者重写。")
    return output
