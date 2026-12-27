"""Build an editable, unreviewed content draft from the existing study evidence.

This study-specific example never supplies its own review approval. Codex must
inspect the prose and sources in a separate context before using export.
"""
from __future__ import annotations
import argparse
import csv
from pathlib import Path
from epistat import core

DEMO = "20261007T195251704571_simulate_demo"
REAL = "20261007T195925714640_analyze_public"

def build(study):
    simfile = f"runs/{DEMO}/report/simulation_summary.csv"
    realfile = f"runs/{REAL}/analysis_results.json"
    auditfile = f"runs/{REAL}/nhanes_audit.json"
    rows = list(csv.DictReader((study / simfile).open(encoding="utf-8")))
    real = core.json_read(study / realfile)["records"]
    audit = core.json_read(study / auditfile)
    numbers = []
    def number(identifier, file, value, fmt=".3f", **location):
        numbers.append({"id": identifier, "path": file, "expected": float(value), "format": fmt, **location})
        return "{{number:" + identifier + "}}"
    simrows, sliderows = [], []
    labels = {"complete_reference": "Complete reference", "complete_case": "Complete case", "mean_imputation": "Mean imputation", "mi_simple": "Ordinary MI", "mi_design": "Design informed MI"}
    for scenario in ["MCAR_30", "MAR_30", "MNAR_30"]:
        for method in labels:
            row = next(x for x in rows if x["scenario"] == scenario and x["method"] == method)
            display = []
            for field, fmt in [("bias", ".4f"), ("coverage_successful", ".1%"), ("coverage_mcse", ".3f"), ("failure_rate", ".1%")]:
                display.append(number(f"{scenario}_{method}_{field}", simfile, row[field], fmt, selector={"scenario": scenario, "method": method}, field=field, run_id=DEMO))
            simrows.append([scenario.replace("_30", ""), labels[method], *display])
            if method in {"mi_simple", "mi_design"}:
                sliderows.append([scenario.replace("_30", ""), "普通 MI" if method == "mi_simple" else "含设计 MI", display[1], display[2]])
    realrows = []
    for i, row in enumerate(real):
        values = [number(f"nhanes_{row['method']}_{field}", realfile, row[field], ".0f" if field == "n" else ".3f", pointer=f"/records/{i}/{field}", run_id=REAL) for field in ["estimate", "lower", "upper", "df", "n"]]
        realrows.append([labels[row["method"]], *values])
    counts = {field: number("nhanes_" + field, auditfile, audit[field], ".0f", pointer="/" + field, run_id=REAL) for field in ["examined_positive_weight", "adult_examined", "analysis_domain_n", "adult_observed_bmi_sbp", "sbp_missing_adults", "strata_count_full_design", "psu_count_full_design"]}
    inputs = ["literature/combined_records.json", "literature/review_matrix.csv", "literature/claim_support.csv", "protocol/literature_verification.md", "protocol/research_protocol_en.md", "config/study.yaml",
              "workflow/deliverables/literature_audit.md", "workflow/deliverables/protocol_audit.md", "workflow/deliverables/experiment_validation.json",
              simfile, realfile, auditfile, f"runs/{DEMO}/manifest.json", f"runs/{REAL}/manifest.json", f"runs/{DEMO}/report/coverage.png",
              "data/raw/download_manifest.json", "data/processed/data_dictionary.csv", f"runs/{REAL}/config_snapshot.json"]
    evidence = {
        "PMID30652356": {"path":"protocol/literature_verification.md", "location":"Morris et al., Abstract and sections 3, 4, 5, 8 in preserved scoped audit", "verification_status":"scoped_prior_inspection"},
        "STATCAN_Reiter2006": {"path":"workflow/deliverables/literature_audit.md", "location":"Official catalogue Description paragraphs 1-3", "verification_status":"abstract_checked"},
        "STATCAN_XuReiter2026": {"path":"workflow/deliverables/literature_audit.md", "location":"Official PDF pages 3-7, printed 259-263", "verification_status":"selected_pages_checked"},
        "DOI_Salih2026": {"path":"workflow/deliverables/literature_audit.md", "location":"Publisher Abstract and How to Cite", "verification_status":"abstract_checked"},
        "PMID40705495": {"path":"protocol/literature_verification.md", "location":"Wang Abstract and preserved scoped sections 3.2, 5, 6; current body retrieval blocked", "verification_status":"scoped_prior_inspection"},
        "DOI_BarnardRubin1999": {"path":"literature/combined_records.json", "location":"source_id=DOI_BarnardRubin1999; fields title, authors, doi, year, journal, volume, issue, pages; publisher verified identity, pooling implementation separately reference-tested", "verification_status":"metadata_checked"}
    }
    return {
        "schema_version":1, "study_id":study.name, "title":"Missing data inference under complex sampling",
        "evidence_class":"DEMONSTRATION", "bibliography":"literature/combined_records.json",
        "inputs":[{"path":p,"sha256":core.digest(study/p)} for p in inputs],
        "citations":list(evidence), "citation_evidence":evidence, "numbers":numbers,
        "document":{"subtitle":"Research protocol and demonstration results report   8 October 2026",
            "sections":[
                {"heading":"Purpose and evidence status", "paragraphs":[
                    "We propose a failure inclusive evaluation of missing covariate workflows for a finite population regression projection under unequal probability stratified cluster sampling. The current results demonstrate the reproducible workflow. Novelty remains unverified and the formal extension remains pending review.",
                    "Simulation planning follows ADEMP, with aims, data generating mechanisms, estimands, methods and performance measures defined before a formal experiment {{cite:PMID30652356}}. Relevant sampling design predictors have established precedents in multiple imputation (MI), including cases where unnecessary predictors yield conservative inference {{cite:STATCAN_Reiter2006}}.",
                    "Recent neighboring methods include survey unit nonresponse imputation using design weights and auxiliary margins {{cite:STATCAN_XuReiter2026}}, delta adjusted missing not at random (MNAR) sensitivity in survey weighted logistic analysis {{cite:DOI_Salih2026}}, and score calibration for complex two phase or pooled designs {{cite:PMID40705495}}. Their targets, data availability and design stages differ from this item missingness benchmark. Changing a dataset or combining familiar methods establishes no novelty.",
                    "The source audit distinguishes verified metadata, downloaded full text, inspected passages and complete article reading. Broad searches remain truncated; closest method formulas and supplements need further review. The present report supports neither a claim of a new estimator nor a publication level method ranking."
                ]},
                {"heading":"Implemented simulation design", "paragraphs":[
                    "Each repetition generates a population of 24000 individuals in four strata, with 200 primary sampling units (PSUs) per stratum and 30 individuals per PSU. The target is the population least squares coefficient of x in y ~ x + z + sex. It differs from the coefficient 0.7 used in the generating equation when omitted design terms correlate with x.",
                    "We draw 5, 8, 11 and 14 clusters without replacement within the strata and observe every person in selected clusters. Inclusion probabilities are n_h/200; weights are 200/n_h. Survey analysis retains strata, clusters and the known population PSU counts for the finite population correction.",
                    "Only x is amputated. Missing completely at random (MCAR) uses a constant probability, missing at random (MAR) depends on observed y and z, and missing not at random (MNAR) depends on x before amputation. Expected missingness is 10% or 30%; realized rates are recorded. The five methods are the unamputated reference, complete cases, mean imputation, ordinary normal regression MI and design informed MI.",
                    "Mean imputation fills missing x with its unweighted observed mean, and its intervals omit imputation uncertainty. Ordinary MI uses the outcome and observed covariates without sampling design predictors. All completed data analyses, including ordinary MI, remain survey weighted.",
                    "Design informed MI includes outcome, observed covariates and a full rank basis of the joint stratum, nested cluster and log weight predictor space. QR removes redundant columns on observed rows. It does not guarantee support for a cluster with no observed x, model congeniality or correct inference under MNAR.",
                    "Every analysis uses design based variance. MI pools coefficients and their design variances with mitools and finite complete data degrees of freedom; intervals use the pooled t quantile. Barnard and Rubin provide the bibliographic small sample degrees of freedom anchor {{cite:DOI_BarnardRubin1999}}. Independent R checks verify the implemented pooling and intervals; this report does not claim a complete article formula review."
                ]},
                {"heading":"Demonstration results at thirty percent missingness", "page_break":False, "paragraphs":[
                    "The historical demonstration uses 100 repetitions per scenario, 10 imputations and 5 iterations. Six scenarios share each repetition's population and sample: there are 100 independent population and sample realizations, 600 scenario repetitions and 3000 method attempts. The table reports conditional coverage among successful fits and the failure rate among all attempts. Monte Carlo standard error (MCSE) quantifies simulation uncertainty.",
                    "These estimates illustrate result provenance and Monte Carlo uncertainty. Differences between methods require prespecified paired comparisons and a larger reviewed experiment. Performance under these particular MNAR scenarios does not establish identification of the missing data distribution."
                ], "tables":[{"caption":"Table 1 Demonstration bias coverage Monte Carlo error and failure rate", "columns":["Mechanism","Method","Bias","Coverage","MCSE","Failures"], "rows":simrows,"column_widths_inches":[0.7,1.75,0.8,0.9,0.75,0.8], "note":"Expected missingness 30%. Bias and coverage are conditional on successful fits. Failure rate retains all attempted repetitions. MCSE is the plug in standard error of conditional coverage, reported as a proportion. Source run 20261007T195251704571_simulate_demo."}]},
                {"heading":"Coverage across all demonstration scenarios", "page_break":False, "paragraphs":["The figure shows conditional coverage with Wilson intervals for finite repetition uncertainty. The dashed line denotes nominal 95% coverage. Common population and sample seeds create paired comparisons across methods and scenarios."],
                 "figures":[{"path":f"runs/{DEMO}/report/coverage.png","width_inches":6.2,"caption":"Figure 1 Actual demonstration coverage from the stored simulation results. Failure denominators and complete metrics remain in the source result table."}]},
                {"heading":"NHANES association example", "page_break":False, "paragraphs":[
                    "The public National Health and Nutrition Examination Survey (NHANES) 2015–2016 demographic, blood pressure and body measurement files are merged one to one by participant identifier SEQN. Body mass index (BMI) and systolic blood pressure (SBP) are the exposure and outcome. The full examined sample with positive mobile examination center (MEC) weights contains "+counts["examined_positive_weight"]+" records. We construct its design with "+counts["strata_count_full_design"]+" masked strata and "+counts["psu_count_full_design"]+" masked PSUs, then use survey subset for the adult analysis domain.",
                    "There are "+counts["adult_examined"]+" examined adults aged at least 20. The observed SBP analysis domain contains "+counts["analysis_domain_n"]+" adults; "+counts["adult_observed_bmi_sbp"]+" also have observed BMI. The "+counts["sbp_missing_adults"]+" adults with missing SBP are excluded from this domain. SBP is the available positive mean of the first three readings; age is top coded at 80.",
                    "The BMI coefficient adjusts for age and recorded sex, with units mmHg per kg/m². The NHANES MI fits use 20 imputations and 5 iterations, as recorded in the run configuration. These are associations within the observed SBP domain. There is no known regression truth, so real data coverage, bias and root mean squared error (RMSE) are not computed. Restriction to observed SBP prevents a direct generalization to all US adults.",
                    "CDC variable definitions and source documentation: DEMO_I https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2015/DataFiles/DEMO_I.htm ; BPX_I https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2015/DataFiles/BPX_I.htm ; BMX_I https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2015/DataFiles/BMX_I.htm . The bound download manifest records official file URLs and checksums; the bound data dictionary records selected variables. The files were downloaded on 7 October 2026 in SAS XPORT format. WTMEC2YR supplies MEC weights; SDMVSTRA and SDMVPSU identify masked strata and PSUs. BMXBMI, BPXSY1–BPXSY3, RIDAGEYR and RIAGENDR define BMI, SBP readings, age and recorded sex. These metadata files contain no participant records."
                ],"tables":[{"caption":"Table 2 Design weighted BMI associations and finite degrees of freedom intervals", "columns":["Method","Estimate","Lower 95%","Upper 95%","df","Records"],"rows":realrows,"column_widths_inches":[1.8,0.95,1.0,1.0,0.8,0.95],"note":"95% t intervals retain survey and MI degrees of freedom. Source run 20261007T195925714640_analyze_public. The SBP rule is a demonstration measurement definition, not a hypertension diagnosis."}]},
                {"heading":"Formal extension and decision conditions", "page_break":False, "paragraphs":[
                    "RQ1 is the recommended candidate: map interval reliability under sparse clusters, small survey degrees of freedom and alternative practical design encodings. RQ2 considers prespecified MNAR delta sensitivity under unequal weights for the continuous finite population target. RQ3 studies resampling and imputation order for survey weighted prediction and requires a separate estimand and deployment workflow.",
                    "The implemented benchmark does not yet contain a registered factorial grid, a multilevel comparator, delta sensitivity or predictive validation. A formal extension needs targeted full text comparisons, quantified weight distributions, support diagnostics, paired contrasts and prespecified Monte Carlo precision. Formal settings alone cannot supply these missing elements.",
                    "Candidate failure conditions include absence of a distinct contribution after full text comparison, inadequate precision, unsupported imputation in all missing clusters and poor calibration of the complete data reference. Reproducible benchmark results, null differences and failed methods remain reportable outcomes.",
                    "Task acceptance verifies the declared workflow deliverables and evidence boundaries. It does not approve the formal protocol, identify MAR in observed data, certify novelty or authorize a substantive manuscript conclusion. All supplied results remain demonstrations."
                ]}
            ]},
        "slides":[
            {"title":"复杂抽样下的缺失数据推断", "paragraphs":["研究问题：缺失协变量的处理能否保留可靠区间？","当前交付：可追溯流程、模拟与 NHANES 关联样例","结果为演示；正式方案待审核，创新尚未证实"],"citations":[]},
            {"title":"已有证据与候选贡献", "paragraphs":["设计信息纳入插补已有经典依据","近期已有校准、辅助边际和 MNAR 敏感性方法","候选贡献：明确目标参数下的可靠性与失败边界","检索有截断，关键全文比较仍待补齐"],"citations":["STATCAN_Reiter2006","STATCAN_XuReiter2026","DOI_Salih2026","PMID40705495"]},
            {"title":"目标参数与抽样设计", "paragraphs":["目标：每次有限总体的回归投影系数","四层整群抽样；层内抽取5、8、11、14个 PSU","纳入概率 n_h /200；权重为其倒数","保留层、PSU、有限总体修正和设计自由度"],"citations":[]},
            {"title":"比较方法与推断规则", "paragraphs":["无缺失参考、完整病例、均值插补、普通 MI、含设计 MI","MCAR、MAR、MNAR；预期缺失10%与30%","MI 合并系数与设计方差，使用有限自由度 t 区间","QR 排除冗余列；仍需检查全缺失 PSU 与模型支持"],"citations":["PMID30652356","DOI_BarnardRubin1999"]},
            {"title":"NHANES 样本与分析域", "paragraphs":["正 MEC 权重检查样本 "+counts["examined_positive_weight"]+" → 成年人 "+counts["adult_examined"],"有 SBP 的分析域 "+counts["analysis_domain_n"]+"；BMI 与 SBP 完整 "+counts["adult_observed_bmi_sbp"],"先建完整检查样本设计，再进行亚总体分析","调整年龄与性别；结果为关联，不作因果解释"],"citations":[]},
            {"title":"演示覆盖率与 Monte Carlo 误差", "paragraphs":["预期缺失30%；每场景100次重复","表中覆盖率按成功拟合计算；MCSE 以比例报告"],"table":{"columns":["机制","方法","覆盖率","MCSE"],"rows":sliderows},"citations":[]},
            {"title":"当前证据的局限", "paragraphs":["100个独立总体与样本；600个场景重复不是600个独立总体","当前未实施正式因子扩展、多层比较或 delta 敏感性","MNAR 设定不能证明真实数据机制；NHANES 没有已知真值","局部阅读、全文获取与阅读全文分别记录"],"citations":[]},
            {"title":"下一步与研究停止条件", "paragraphs":["推荐 RQ1：小自由度、稀疏 PSU 与编码选择的可靠性边界","补全文比较、配对指标、MCSE 目标和支持诊断","新目标或新方法先实现并独立核对，再审核正式方案","若前沿证据已覆盖候选差异，转为可复现基准贡献"],"citations":[]}
        ], "review":{"status":"pending", "notes":"Separate native Codex context must review the complete content and provenance."}
    }

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    core.json_write(args.output, build(core.study_path("survey_missingness")))
