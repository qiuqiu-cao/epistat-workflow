from __future__ import annotations
from pathlib import Path
import html
import json
import math
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.stats import norm
from .simulation_contract import checkpoints, check_result_grid
from .core import verify_formal_job, verify_execution, json_read, json_write, now, digest, report_input_files


def diagnostic_fields(record):
    diagnostics = record.get("imputation_diagnostics", {}) or {}
    basis = record.get("imputation_basis", {}) or {}
    support = basis.get("support", {}) if isinstance(basis, dict) else {}
    pooling = diagnostics.get("pooling", {}) if isinstance(diagnostics, dict) else {}
    fields = {"imputation_diagnostics": json.dumps(diagnostics, ensure_ascii=False)}
    for name in ["within_variance", "between_variance", "total_variance", "min_complete_df", "pooled_df", "missing_information"]:
        fields["mi_" + name] = pooling.get(name, np.nan)
    for name in ["in_domain_psus", "unsupported_psus_n", "psu_distribution_omitted"]:
        fields["imputation_" + name] = support.get(name, np.nan)
    return fields

def flatten_checkpoints(run):
    rows = []
    manifest = json_read(run / "manifest.json")
    verify_execution(run, manifest)
    signature = manifest["signature"]
    for path, checkpoint in checkpoints(run, signature["config"], signature["profile"]):
        for record in checkpoint["records"]:
            row = {k: checkpoint[k] for k in ["scenario", "mechanism", "rate", "replicate", "sample_seed", "sample_n", "population_n", "missing_fraction"]}
            if "missing_seed" in checkpoint:
                row.update(missing_seed=checkpoint["missing_seed"], mi_seed=checkpoint["mi_seed"])
            row.update({k: v for k, v in record.items() if k not in ["warnings", "imputation_events", "imputation_basis", "imputation_diagnostics"]})
            row["warnings"] = str(record.get("warnings", [])); row["imputation_events"] = str(record.get("imputation_events", []))
            row["imputation_basis"] = str(record.get("imputation_basis", {}))
            row.update(diagnostic_fields(record))
            row["checkpoint"] = path.name
            rows.append(row)
    frame = pd.DataFrame(rows)
    check_result_grid(frame, signature["config"], signature["profile"])
    return frame


def proportion_uncertainty(successes, attempts):
    if attempts < 1:
        return np.nan, np.nan, np.nan
    p = successes / attempts
    z = norm.ppf(0.975)
    den = 1 + z*z/attempts
    center = (p + z*z/(2*attempts))/den
    half = z*math.sqrt(p*(1-p)/attempts + z*z/(4*attempts*attempts))/den
    return math.sqrt(p*(1-p)/attempts), max(0.0, center-half), min(1.0, center+half)

def summarize(frame):
    rows = []
    for (scenario, method), group in frame.groupby(["scenario", "method"], sort=True):
        good = group[group.status == "ok"]
        n = len(good); total = len(group)
        row = {"scenario": scenario, "method": method, "attempts": total, "successful": n,
               "failure_rate": 1 - n / total, "mean_elapsed_seconds": group.elapsed_seconds.mean(),
               "mean_missing_fraction": group.missing_fraction.mean(),
               **{key: np.nan for key in ["bias", "rmse", "coverage_successful", "coverage_mcse", "coverage_wilson_lower",
                    "coverage_wilson_upper", "bias_mcse", "rmse_mcse", "mean_interval_width"]},
               "coverage_all_attempts": 0.0}
        if n:
            error = good.estimate.to_numpy(float) - good.truth.to_numpy(float)
            coverage = float(good.covered.mean()); rmse = float(np.sqrt(np.mean(error**2)))
            z = norm.ppf(0.975); den = 1+z*z/n
            center = (coverage+z*z/(2*n))/den
            half = z*math.sqrt(coverage*(1-coverage)/n+z*z/(4*n*n))/den
            row.update(bias=float(error.mean()), rmse=rmse, coverage_successful=coverage,
                       coverage_mcse=math.sqrt(coverage*(1-coverage)/n), coverage_wilson_lower=center-half,
                       coverage_wilson_upper=center+half,
                       bias_mcse=float(np.std(error, ddof=1)/math.sqrt(n)) if n>1 else np.nan,
                       rmse_mcse=float(np.std(error**2, ddof=1)/math.sqrt(n)/(2*rmse)) if n>1 and rmse>0 else np.nan,
                       coverage_all_attempts=float(good.covered.sum()/total),
                       mean_interval_width=float((good.upper-good.lower).mean()))
        covered = int(good.covered.sum()) if n else 0
        all_mcse, all_lower, all_upper = proportion_uncertainty(covered, total)
        failure_mcse, failure_lower, failure_upper = proportion_uncertainty(total-n, total)
        row.update(coverage_all_attempts_mcse=all_mcse,
                   coverage_all_attempts_wilson_lower=all_lower, coverage_all_attempts_wilson_upper=all_upper,
                   failure_rate_mcse=failure_mcse, failure_rate_wilson_lower=failure_lower,
                   failure_rate_wilson_upper=failure_upper,
                   mean_interval_width_mcse=float((good.upper-good.lower).std(ddof=1)/math.sqrt(n)) if n>1 else np.nan)
        rows.append(row)
    return pd.DataFrame(rows)

def markdown_table(frame, cols=None):
    f = frame[cols] if cols else frame
    lines = ["| " + " | ".join(f.columns) + " |", "| " + " | ".join(["---"]*len(f.columns)) + " |"]
    for _, row in f.iterrows():
        def cell(v):
            if isinstance(v, float): return f"{v:.4f}" if math.isfinite(v) else "NA"
            return str(v).replace("|", "/").replace("\n", " ")
        lines.append("| " + " | ".join(cell(v) for v in row) + " |")
    return "\n".join(lines)

def report_run(run):
    meta = json_read(run / "manifest.json")
    signature = meta["signature"]
    simulation = signature["kind"] == "simulate"
    out = run / "report"
    if out.resolve() != run.resolve() / "report":
        raise ValueError("Report output path escapes its run")
    verify_execution(run, meta, required=True)
    if signature.get("profile") == "formal":
        verify_formal_job(run, meta)
    if not simulation:
        if meta.get("status") != "complete":
            raise ValueError("Incomplete analysis")
    out.mkdir(exist_ok=True)
    if any(not p.resolve().is_relative_to(run.resolve()) for p in out.iterdir()):
        raise ValueError("Report output path escapes its run")
    for name in ["report.html", "report.md", "replicate_results.csv", "simulation_summary.csv", "nhanes_results.csv",
                 "coverage.png", "coverage.pdf", "artifact_manifest.json", "artifact_manifest.json.tmp"]:
        if not out.resolve().is_relative_to(run.resolve()) or not (out / name).resolve().is_relative_to(run.resolve()):
            raise ValueError("Report output path escapes its run")
    if simulation:
        if meta.get("status") != "complete":
            raise ValueError("A complete simulation is required before rebuilding a report")
        raw = flatten_checkpoints(run)
        if raw.empty: raise ValueError("No completed checkpoints")
        summary = summarize(raw)
        raw.to_csv(out / "replicate_results.csv", index=False, encoding="utf-8")
        summary.to_csv(out / "simulation_summary.csv", index=False, encoding="utf-8")
        fig, ax = plt.subplots(figsize=(10, 4.8))
        scenarios = list(summary.scenario.unique()); methods = list(summary.method.unique())
        for i, method in enumerate(methods):
            subset = summary[summary.method == method].set_index("scenario").reindex(scenarios)
            x = np.arange(len(scenarios))+(i-(len(methods)-1)/2)*0.12
            if "coverage_successful" in subset:
                y = subset.coverage_successful.to_numpy(float)
                yerr = np.vstack([y-subset.coverage_wilson_lower.to_numpy(float), subset.coverage_wilson_upper.to_numpy(float)-y])
                ax.errorbar(x, y, yerr=yerr, fmt="o", capsize=2, label=method, markersize=4)
        ax.axhline(signature["config"]["confidence"], color="black", linestyle="--", linewidth=1)
        ax.set(xticks=np.arange(len(scenarios)), xticklabels=scenarios, ylabel="Coverage among successful fits", ylim=(0,1.03),
               title=f"{signature['profile'].upper()} — finite-population interval coverage (Wilson intervals)")
        ax.legend(fontsize=8, loc="lower left"); fig.tight_layout()
        fig.savefig(out / "coverage.png", dpi=220); fig.savefig(out / "coverage.pdf"); plt.close(fig)
        table = markdown_table(summary, ["scenario", "method", "attempts", "failure_rate", "bias", "rmse", "coverage_successful", "coverage_all_attempts", "coverage_mcse", "mean_interval_width"])
        body = ("## 模拟结果\n\n" + table + "\n\n![Coverage](coverage.png)\n\n"
                "覆盖率按成功拟合计算，同时保留失败率和全部尝试覆盖率；不要据此忽略失败方法。Wilson 区间用于呈现有限重复的不确定性。"
                "各场景共享总体与抽样随机数，以便比较；总体真值在每次重复中重新计算。\n\n"
                "100 次重复时，真实覆盖率接近 0.95 的 Monte Carlo 标准误约为 0.0218；正式研究默认 2000 次，仍需检查实际 MCSE。"
                "均值插补区间未计入插补不确定性，是故意保留的弱基线。\n")
    else:
        results = json_read(run / "analysis_results.json")
        frame = pd.DataFrame([{**{k: v for k, v in r.items() if k not in ["warnings", "imputation_events", "imputation_basis", "imputation_diagnostics"]}, **diagnostic_fields(r)} for r in results["records"]])
        for col in ["estimate", "se", "df", "lower", "upper", "n"]:
            if col not in frame: frame[col] = np.nan
        frame.to_csv(out / "nhanes_results.csv", index=False, encoding="utf-8")
        audit = json_read(run / "nhanes_audit.json")
        table = markdown_table(frame, ["method", "status", "estimate", "se", "df", "lower", "upper", "n"])
        body = ("## NHANES 2015–2016 关联分析\n\n" + table + "\n\n"
                f"成年人检查记录 {audit['adult_examined']} 条，BMI 与血压完整记录 {audit['adult_observed_bmi_sbp']} 条；"
                f"分析域为成年人且收缩压有观测的 {audit['analysis_domain_n']} 条记录。\n\n"
                "回归调整年龄与调查记录性别。BMI 系数单位为 mmHg/(kg/m²)。构造完整 MEC 检查样本设计后进行亚总体分析。"
                "分析域排除了血压缺失记录，因此不能直接宣称结果代表所有美国成年人；真实数据没有已知真值，不报告覆盖率。"
                "各方法的差异是演示结果，不能据此选择最接近期望结论的方法。\n\n"
                "年龄在 80 岁处顶端编码；收缩压为前三次正值读数的可用均值。该规则不用于临床诊断。\n")
    status = "FORMAL_CONFIGURATION — requires study-specific review" if signature["profile"] == "formal" else "DEMONSTRATION — not publication evidence"
    md = (f"# {run.name}\n\n## Material Passport\n\nStatus: {meta['status']}\n\nEvidence class: {status}\n\n"
          f"Created: {meta['created_at']}\n\nCode SHA-256: `{signature['code_sha256']}`\n\n"
          "## 来源与解释边界\n\n所有数字来自本次运行文件；方法、配置、依赖和输入校验值见 manifest.json。"
          "关联不代表因果；模拟优势不代表真实数据可部署性；MNAR 下 MAR 插补不保证无偏。"
          "插补的共线性剔除、奇异拟合和其他警告保存在逐次记录中，正式研究需要检查。\n\n" + body)
    (out / "report.md").write_text(md, encoding="utf-8")
    html_table = (summary if simulation else frame).to_html(index=False, float_format=lambda x: f"{x:.4f}", classes="results")
    (out / "report.html").write_text("<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>Epistat research report</title>"
        "<style>body{font:16px system-ui;max-width:1200px;margin:40px auto;padding:20px;color:#18283b}table{border-collapse:collapse;font-size:13px}td,th{padding:8px;border-bottom:1px solid #ddd}img{max-width:100%}.badge{background:#fff3cd;padding:12px}</style>"
        f"<h1>{html.escape(run.name)}</h1><p class='badge'>{html.escape(status)}</p><p>运行状态：{html.escape(meta['status'])}。报告只呈现可追溯实验结果。</p>"
        + html_table + ("<img src='coverage.png' alt='Coverage with uncertainty intervals'>" if simulation else "")
        + "<p>完整解释、限制与来源见 <a href='report.md'>report.md</a> 和上级目录 manifest.json。关联不代表因果；演示不构成正式研究证据。</p></html>", encoding="utf-8")
    json_write(out / "artifact_manifest.json", {"generated_at": now(), "source_run": run.name,
        "source_inputs_sha256": {p.relative_to(run).as_posix(): digest(p) for p in report_input_files(run, signature["kind"])},
        "reporter_sha256": digest(Path(__file__)),
        "files": {p.name: digest(p) for p in out.iterdir() if p.is_file() and p.name != "artifact_manifest.json"}})
    return out
