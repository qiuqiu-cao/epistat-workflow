"""Return local, reviewed evidence and line-level leads for a user-supplied draft. No authoring or upload."""
from __future__ import annotations

from bisect import bisect_right
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext
from pathlib import Path
import re

from . import discovery, finish, writing_audit as audit, writing_render as render

_IDENT = re.compile(r"(?i)(?:PMID\s*:?\s*|pubmed\.ncbi\.nlm\.nih\.gov/)(\d+)|10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
_CITATION = re.compile(r"(?i)^(?:\{\{cite:|\\cite|\[|PMID|10\.\d{4,9}/)")
_DECLARED_UNIT = re.compile(r"(?:" + audit.UNIT_TEXT + r")\s*[。.)）]?$", re.I)
_TIME = {"小时": "hour", "时": "hour", "天": "day", "日": "day", "周": "week", "月": "month", "年": "year"}


def _ids(value):
    return sorted({"PMID " + match[1] if match[1] else match[0].rstrip(".;,").casefold()
                   for match in _IDENT.finditer(value)})


def _unit(value):
    value = value.strip().casefold()
    if "点" in value or "point" in value:
        return "point"
    if value in {"percent", "％", "%", "百分比", "百分率"}:
        return "percent"
    if value in {"人数", "人", "名", "例", "条", "people", "count", "counts", "participant", "participants",
                 "person", "persons", "patient", "patients", "case", "cases"}:
        return "count"
    compact = re.sub(r"[\s‐‑–·⋅-]", "", value)
    if compact in {"人次", "例次", "次", "次数"} or re.fullmatch(r"(?:visit|event)s?(?:counts?)?", compact):
        return "occurrence"
    if compact.startswith("人") and compact[1:] in _TIME:
        return "person-" + _TIME[compact[1:]]
    if compact.startswith(("person", "participant", "patient")):
        return "person-" + re.sub(r"^(?:person|participant|patient)s?", "", compact).removesuffix("s")
    if compact in _TIME:
        return _TIME[compact]
    if compact.removesuffix("s") in _TIME.values():
        return compact.removesuffix("s")
    return value


def _declared(label):
    # Only the numerator can be compared to the unit of the literal. Keep rate cues separate.
    marker = next((m for m in audit.RATE_MARKER.finditer(label) if m[0] != "每"), None)
    if marker:
        label = label[:marker.start()].rstrip(" （(")
    elif cue := audit.rate_prefix(label, len(label)):
        label = label[:-len(cue)]
    found = _DECLARED_UNIT.search(label.strip())
    return _unit(found[0].rstrip("。.)）")) if found else ""


def _rate(item):
    return bool(audit.RATE_MARKER.search(item.get("meaning", "")))


def _wrong_unit(unit, item):
    return bool(unit and unit != item["unit"] and (item["unit"] or not _rate(item)))


def _scale(text, start, end):
    multiplier, unit, denominator = audit.quantity_suffix(text, end)
    prefix = audit.rate_prefix(text, start)
    # The 100 in "per 100 people" is a reporting base, not a rate or an observed headcount.
    base = bool(audit.RATE_MARKER.fullmatch(prefix.strip()))
    return _unit(unit[0]) if unit else "", bool(prefix or denominator), base, multiplier


def _matching(literal, unit, facts):
    """A decimal match is only a search lead. Never invent units or convert ratios to percentages."""
    raw = "".join(literal.split()).translate(str.maketrans("−－＋", "--+", ","))
    matches, wrong_unit = [], []
    try:
        shown = Decimal(raw)
        if not shown.is_finite() or abs(shown.as_tuple().exponent) > 320 or len(raw) > 350:
            return matches, wrong_unit
        with localcontext() as ctx:
            ctx.prec = 700
            for key, item in facts.items():
                exact = Decimal(str(item["value"]))
                if exact != shown:
                    # Never interpret a printed zero or a headcount as a rounded nonzero fraction.
                    if (shown == 0 or "." not in raw and "e" not in raw.casefold()
                            or all(exact.quantize(shown, rounding=rule) != shown
                                   for rule in (ROUND_HALF_EVEN, ROUND_HALF_UP))):
                        continue
                if _wrong_unit(unit, item):
                    wrong_unit.append(key)
                else:
                    matches.append(key)
    except InvalidOperation:
        return [], []
    return matches, wrong_unit


def _case_hint(body, position, roles):
    """Only disambiguate explicit, unambiguous labels within one local clause."""
    # Protect decimal points in estimates, commas in thousands and token internals.
    masked = audit.PROTECTED.sub(lambda m: " " * len(m[0]), body)
    start, end = 0, len(body)
    for boundary in audit._CLAUSE.finditer(masked):
        if boundary.start() < position:
            start = boundary.end()
        else:
            end = boundary.start()
            break
    clause = masked[start:end]
    labels = set()
    for role, pattern in (
        ("origin", r"\b(?:origin|derivation|development)(?:\s+(?:sample|cohort|set))?\b|来源(?:组|周期|样本|队列)|推导(?:组|队列)"),
        ("holdout", r"\b(?:holdout|held[- ]out)(?:\s+(?:sample|cohort|set))?\b|留出(?:组|周期|样本|队列|集)?"),
    ):
        if roles.get(role) and re.search(pattern, clause, re.I):
            labels.add(roles[role])
    return next(iter(labels)) if len(labels) == 1 else None


def _readback(text, facts, sources, design, original, roles):
    """Keep ordinary drafts usable. No adopted claims, even for an exact reference identifier."""
    report = audit.diagnose(text, design, original=original)
    checks = []
    cross_line_modifiers = {match.start() for match in render.TOKEN.finditer(text)
                            if render.numeric_modifier(text, match)}
    known = {key for source in sources for key in source["identifiers"]}
    # Parse the original stream once. A spaced sign or a unit can be on another line.
    bodies = text.split("\n")
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    for hit in audit.PROTECTED.finditer(text):
        token = hit[0]
        line = bisect_right(starts, hit.start())
        column = hit.start() - starts[line - 1]
        row = dict(line=line, column=column + 1, literal=token)
        expected = _case_hint(bodies[line - 1], column, roles)
        binding = render.TOKEN.search(token)
        multiplier = None
        rate = base = False
        if binding and binding[1] == "number":
            key = binding[2]
            row.update(fact=key, check="unknown_binding")
            unit, rate, base, multiplier = _scale(text, hit.start(), hit.start() + binding.end())
            if key in facts:
                modified = hit.start() + binding.start() in cross_line_modifiers
                rate = rate or _rate(facts[key])
                wrong_unit = _wrong_unit(unit, facts[key])
                row.update(check="modified_binding" if modified else "unit_conflict" if wrong_unit else
                           "case_conflict" if expected and facts[key]["case"] != expected else "check_context")
        elif _CITATION.match(token):
            keys = _ids(token)
            row.update(identifiers=keys, check="check_source_passage" if keys and set(keys) <= known
                       else "unlocated_reference")
        else:
            number = audit.LITERAL.search(token)
            if number is None:
                continue
            unit, rate, base, multiplier = _scale(text, hit.start(), hit.start() + number.end())
            candidates, wrong = _matching(number[0], unit, facts)
            if multiplier:
                candidates, wrong = [], []  # The displayed coefficient is not the scaled quantity.
            elif base:
                row["base_matches"], candidates = candidates, []
            elif unit or rate:
                other = [key for key in candidates if _rate(facts[key]) != rate]
                if other:
                    row["other_scales"] = other
                    candidates = [key for key in candidates if _rate(facts[key]) == rate]
            rate = rate or bool(row.get("other_scales")) or any(_rate(facts[key]) for key in candidates)
            row.update(check="check_context" if len(candidates) == 1 else "ambiguous" if candidates else
                       "denominator_check" if base or row.get("other_scales") else "unit_conflict" if wrong else "untraced",
                       candidates=candidates, unit_conflicts=wrong)
            if expected and candidates and all(facts[key]["case"] != expected for key in candidates):
                row["check"] = "case_conflict"
            # A leading list marker may also be a sign. Keep it for manual reading.
            if re.match(r"[+-]\s", token) and not bodies[line-1][:column].strip():
                row["check"] = "ambiguous"
        if multiplier and not _CITATION.match(token):
            row["multiplier"] = multiplier[1]
            if row["check"] not in ("unknown_binding", "case_conflict", "modified_binding"):
                row["check"] = "scale_check"
        if rate:
            row["denominator_check"] = True
            if base:
                row["scale_base"] = True
            if row["check"] == "check_context":
                row["check"] = "denominator_check"
        if expected:
            row["expected_case"] = expected
        checks.append(row)
    for line, body in enumerate(bodies, 1):
        rest = render.TOKEN.sub("", body)
        if "{{" in rest or "}}" in rest:
            checks.append(dict(line=line, check="malformed_binding"))
    checks.sort(key=lambda item: item["line"])
    return dict(design=design, checks=checks, issues=report["issues"], claim_support="UNVERIFIED",
                draft_sha256=render.digest_bytes(text.encode("utf-8")), human_review_required=True)


def _sources(study, handoff):
    rows = []
    roles = {}
    if handoff["discovery"]:
        plan, digest = discovery._read_plan(study / "protocol/discovery.json")
        if digest != handoff["discovery"]["plan_sha256"]:
            raise ValueError("Source anchors changed after review")
        roles = {k: plan["lesson"][k] for k in ("origin", "holdout")}
        rows.extend((r["source"], r["location"]) for r in plan["anchors"])
    for case in handoff["cases"]:
        rows.extend((r["source"], r["location"]) for r in case.get("targets", []))
    return roles, [dict(source=source, location=location, identifiers=_ids(source + " " + location),
                 claim_support="UNVERIFIED") for source, location in dict.fromkeys(rows)]


def evidence(study, *, draft=None, original=None, design=audit.DEFAULT_DESIGN):
    if design not in audit.DESIGNS:
        raise ValueError("Unknown manuscript design")
    study = Path(study).resolve(strict=True)
    report = finish.inspect_study(study)
    out = dict(study=study.name, status=report["status"], sent=False, author="Gemini",
               scientific_approval="UNVERIFIED", formal_review_effect="none", audience="local_review_only")
    if report["status"] != "ready_for_user":
        return dict(out, actions=[{k: row[k] for k in ("action", "case") if k in row} for row in report["actions"]],
                    blockers=[{k: row[k] for k in ("reason", "case", "cases") if k in row}
                              for row in report["blockers"]])
    handoff = report["handoff"]
    facts = {}
    cases = {}
    for case in handoff["cases"]:
        name = case["case"]
        cases[name] = {k: v for k, v in case.items() if k != "fields"}
        for key, field in case.get("fields", {}).items():
            unit = _declared(field["meaning"])
            facts[f"{name}.{key}"] = dict(**field, case=name, unit=unit, pointer="/output/" + key)
    roles, sources = _sources(study, handoff)
    out.update(cases=cases, facts=facts, sources=sources, roles=roles, discovery=handoff["discovery"],
               instructions=handoff["instructions"], status="exploratory_only")
    if draft is not None:
        out["readback"] = _readback(draft, facts, sources, design, original, roles)
    if finish.inspect_study(study) != report:
        raise ValueError("Evidence changed during manuscript check")
    return out


def summary(report):
    lines = [f"# {report['study']} · 本地证据核对", "",
             "仅供本地核查。GPT 负责检验和核实，正文由用户交给 Gemini。未发送材料，也未取得正式研究审批。"]
    if report["status"] != "exploratory_only":
        lines += ["", "## 交接前尚需处理"]
        for item in report["actions"] + report["blockers"]:
            lines.append(f"- {item.get('case') or '研究'}  {item.get('action') or item['reason']}")
        return "\n".join(lines)
    if "readback" in report:
        review = report["readback"]
        lines += ["", "## 回稿待核项", "", "相同的数值只能帮助定位。须逐项核对分母、方向、单位、舍入、引文原文及适用条件。"]
        labels = dict(check_context="核对语境", case_conflict="样本疑似错配", unit_conflict="单位疑似冲突",
                      denominator_check="核对分母与时间尺度",
                      scale_check="核对数值倍率",
                      check_source_passage="回查引文原文", unlocated_reference="引文待定位", unknown_binding="未登记字段",
                      modified_binding="字段被拼接或额外修饰", ambiguous="多个同值字段", untraced="数值待定位",
                      malformed_binding="字段标记不完整")
        for item in review["issues"]:
            lines.append(f"- L{item['line']}  {item['code']}  {item['advice']}")
        for item in review["checks"]:
            choices = ([item["fact"]] if "fact" in item else item.get("candidates") or item.get("identifiers") or [])
            label = labels[item["check"]]
            if item.get("multiplier"):
                label += "（" + item["multiplier"] + "）"
            if item.get("denominator_check") and item["check"] != "denominator_check":
                label += "，核对分母与时间尺度"
            if item.get("scale_base"):
                label += "，计量基数不一定是样本量"
            lines.append(f"- L{item['line']}  {item.get('literal', '')}  {label}  {', '.join(choices)}")
            if item.get("base_matches"):
                lines.append("  - 仅与基数同值，待查 " + "、".join(item["base_matches"]))
            if item.get("unit_conflicts"):
                lines.append("  - 单位疑似冲突的字段 " + "、".join(item["unit_conflicts"]))
            if item.get("other_scales"):
                lines.append("  - 同值但分母标记不同，另查 " + "、".join(item["other_scales"]))
    lines += ["", "## 证据范围", "", report["instructions"]]
    decision = report.get("discovery")
    if decision:
        lines += ["", "竞争预测中仍相容的模式包括 " + ("、".join(decision["remaining"]) or "无")
                  + "。这只适用于预先列出的预测。机制、独立性和创新性仍须另查。"]
        if decision["follow_up"].get("inconclusive"):
            lines.append("以下区间未能区分两种预测，不能据此排除解释或采纳迁移结论。"
                         + "、".join(decision["follow_up"]["inconclusive"]))
    for name, case in report["cases"].items():
        lines += ["", f"### {name} · {case['scope']}", "",
                  f"结果文件 {case['result']['path']}  SHA-256 {case['result']['sha256']}",
                  f"复核快照 {case['snapshot']}",
                  f"来源检查 {case['provenance']['status']}  {case['provenance'].get('registration', '')}",
                  f"历史记录 {case['history_entries']} 条，其中中断 {case['interrupted_attempts']} 条，"
                  f"曾记录问题 {case['unresolved_at_prior_review']} 条。"]
        if "estimand" not in case:
            if "recalculation" in case:
                check = case["recalculation"]
                method = "独立算术核对" if check["method"] == "exact_csv_arithmetic" else "双份 R 执行结果比对"
                lines.append(f"{method}一致。仍须独立检查数据来源、研究设计和方法，不据此认定事实。")
            lines.append("本案只提供本地文件定位，未提取私人结果数字。")
            continue
        lines += ["", case["question"], case["estimand"], case["baseline"], case["decision"],
                  "竞争解释为 " + case["alternative"], "若被推翻，" + case["if_refuted"],
                  "解释边界包括 " + case["gap"], ""]
        for row in case["tests"] + case["probe"]:
            decision_text = {True: "符合预设条件", False: "不符合预设条件", None: "证据不足，无法判定"}[row["consistent"]]
            lines.append(f"- {decision_text}。{row['meaning']}  {row['left']} {row['observed_left']}，"
                         f"{row['right']} {row['observed_right']}。")
            if "right_to_left_scale" in row:
                lines.append(f"  上面列的是原值。判定前右值乘以 {row['right_to_left_scale']}，容差按左侧单位。")
            if "interval" in row:
                lines.append(f"  左减右的区间 [{row['observed_lower']}, {row['observed_upper']}]，"
                             f"{row['interval']['basis']}。判据 {row['expect']}，界值 {row['tolerance']}。")
        for row in case["targets"]:
            lines.append(f"- 核对 {row['field']}  参考 {row['value']}  实算 {row['actual']}  绝对容差 {row['tolerance']}")
        if case["limitations"]:
            lines.append("待保留的限制项包括 " + "、".join(case["limitations"]) + "。详见本地审查记录。")
        lines += ["", "| 字段 | 数值 | 含义与单位 |", "|---|---:|---|"]
        for key, fact in report["facts"].items():
            if fact["case"] == name:
                label = fact["meaning"].replace("|", r"\|").replace("\n", " ")
                lines.append(f"| {key} | {fact['value']} | {label} |")
    lines += ["", "## 文献与来源定位", "", "以下只列方案中的定位线索。引文是否支持具体论断仍须核对。"]
    for source in report["sources"]:
        lines.append(f"- {source['source']}  {source['location']}")
    if not report["sources"]:
        lines.append("当前没有可从登记方案提取的来源位置。")
    return "\n".join(lines) + "\n"
