"""Integration tests for ppt-effects adaptation, headless rendering, and epistat export bridge."""
from __future__ import annotations

import base64
import importlib.util
import json
from pathlib import Path
import subprocess

import pytest

from epistat import capabilities, core, exports


TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAKEklEQVR4nO3NsQ0AAAjDMO5fNCCDkC6e"
    "VdL07BwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAADg3QJ7AAH6096nAAAAAElFTkSuQmCC"
)


def _load_script(name: str, rel_path: str):
    path = core.ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seal(manifest: dict) -> dict:
    manifest["review"] = {
        "status": "accepted",
        "reviewer": "Codex independent reviewer",
        "context": "independent",
        "content_sha256": exports.content_sha256(manifest),
    }
    return manifest


def _build_study_fixture(tmp_path: Path, n_slides: int = 6) -> tuple[Path, Path]:
    study = tmp_path / "bp_demo"
    bib = study / "literature/combined_records.json"
    bib.parent.mkdir(parents=True)
    bib.write_text(json.dumps([
        {
            "source_id": "Tobin2005",
            "title": "Adjusting for treatment effects in studies of quantitative traits",
            "authors": ["Tobin, MD", "Sheehan, NA"],
            "year": 2005,
            "journal": "Stat Med",
            "doi": "10.1002/sim.2165",
            "pmid": "16152135",
            "metadata_verified": True,
            "fulltext_read": False,
            "claim_supported": True,
        }
    ]), encoding="utf-8")

    run = study / "runs/demo_run"
    run.mkdir(parents=True)
    (run / "result.csv").write_text(
        "workflow,beta,coverage\nW1_naive,2.15,0.620\nW6_censored_mi,3.42,0.948\n",
        encoding="utf-8",
    )
    core.json_write(run / "manifest.json", {
        "run_id": "demo_run",
        "status": "complete",
        "signature": {"profile": "demo"},
    })
    fig = study / "figures/forest.png"
    fig.parent.mkdir(parents=True)
    # Write a valid 160x120 solid PNG using doc-runtime Pillow if available, else minimal PNG
    doc_py = core.json_read(core.ROOT / "config/tool_runtime.json").get("python", "")
    if doc_py and Path(doc_py).is_file():
        subprocess.run(
            [doc_py, "-c", "from PIL import Image; Image.new('RGB',(320,200),(24,58,106)).save(r'" + str(fig) + "')"],
            check=True,
        )
    else:
        fig.write_bytes(TINY_PNG)

    inputs = [
        {"path": p.relative_to(study).as_posix(), "sha256": core.digest(p)}
        for p in (bib, run / "result.csv", run / "manifest.json", fig)
    ]
    slides = [
        {"title": "降压药掩蔽效应与复杂抽样插补", "paragraphs": ["NHANES 成人实证与有限总体模拟汇报 {{cite:Tobin2005}}"], "citations": ["Tobin2005"]},
        {"title": "核心科学问题", "paragraphs": ["服药人群实测收缩压被人为压低，直接回归斜率为 {{number:beta_w1}} mmHg。"]},
        {"title": "森林图与可视化对比", "paragraphs": ["右删失多重插补恢复潜在斜率至 {{number:beta_w6}} mmHg。"],
         "figure": {"path": "figures/forest.png", "caption": "图1：不同工作流斜率估计对比"}},
        {"title": "有限总体模拟覆盖率对比", "paragraphs": ["Barnard-Rubin 有限设计自由度区间表现："],
         "table": {"columns": ["工作流", "斜率估计", "95% CI 覆盖率"],
                   "rows": [["W1 常规回归+MI", "{{number:beta_w1}}", "62.0%"],
                            ["W6 随机右删失MI", "{{number:beta_w6}}", "{{number:cov_w6}}"]]}},
        {"title": "方法学与公卫建议", "paragraphs": ["严格区分描述性达标目标与病因学潜在生理目标 {{cite:Tobin2005}}。"]},
        {"title": "致谢与汇报总结", "paragraphs": ["感谢审阅，演示结果等待正式实验核验。"]},
    ][:n_slides]

    manifest = _seal({
        "schema_version": 1,
        "study_id": "bp_demo",
        "title": "复杂抽样回归中降压药掩蔽效应基准研究",
        "evidence_class": "DEMONSTRATION",
        "inputs": inputs,
        "citations": ["Tobin2005"],
        "numbers": [
            {"id": "beta_w1", "path": "runs/demo_run/result.csv", "selector": {"workflow": "W1_naive"}, "field": "beta", "expected": 2.15, "format": ".2f"},
            {"id": "beta_w6", "path": "runs/demo_run/result.csv", "selector": {"workflow": "W6_censored_mi"}, "field": "beta", "expected": 3.42, "format": ".2f"},
            {"id": "cov_w6", "path": "runs/demo_run/result.csv", "selector": {"workflow": "W6_censored_mi"}, "field": "coverage", "expected": 0.948, "format": ".1%"},
        ],
        "document": {"sections": [{"heading": "Summary", "paragraphs": ["Slope {{number:beta_w1}} vs {{number:beta_w6}} ({{number:cov_w6}}) {{cite:Tobin2005}}."]}]},
        "slides": slides,
    })
    manifest_path = study / "manuscript/export_manifest.json"
    manifest_path.parent.mkdir(parents=True)
    core.json_write(manifest_path, manifest)
    return study, manifest_path


def test_advisor_recommends_project_scoped_ppt_effects():
    advisor = _load_script("advisor_live", "scripts/research_skill_advisor.py")
    res = advisor.recommend(core.ROOT, "figures", ["academic_presentation"])
    assert len(res["suggestions"]) == 1
    item = res["suggestions"][0]
    assert item["id"] == "ppt-effects"
    assert item["status"] == "available"
    assert item["recommendation"] == "optional_only"
    assert res["scientific_review_status"] == "UNVERIFIED"


def test_capabilities_report_ppt_effects_and_doc_runtime_ready():
    caps = capabilities.tool_capabilities()
    assert caps["documents"]["status"] == "ready"
    assert caps["slides"]["status"] == "ready"
    assert caps["slides"]["ppt_effects"]["status"] == "ready"
    assert caps["slides"]["ppt_effects"]["motion_effects"] == 17


@pytest.mark.parametrize("tpl,pal", [("academic0", "academic-red"), ("nav1", "academic-green")])
def test_epistat_export_ppt_effects_end_to_end_and_visual_review(tmp_path, tpl, pal):
    runtime_cfg = core.ROOT / "config/tool_runtime.json"
    if not runtime_cfg.is_file():
        pytest.skip("tool_runtime.json not configured")
    study, manifest_path = _build_study_fixture(tmp_path, n_slides=6)
    record = exports.export_study(study, manifest_path, "pptx", ppt_template=tpl, ppt_palette=pal)
    assert record["issues"] == [], record["issues"]
    assert record["status"] == "generated_unverified"
    assert record["presentation"]["engine"] == "ppt-effects"
    assert record["presentation"]["template"] == tpl
    assert len(record["pages"]["pptx"]) == 6

    export_dir = Path(record["path"])
    assert (export_dir / "output/research_brief.pptx").is_file()
    assert (export_dir / "qa/pptx/contact_sheet.png").is_file()

    # Verify visual acceptance gate transitions cleanly after inspecting all 6 rendered slide hashes
    accepted = exports.register_visual_review(
        export_dir,
        reviewer="Codex visual QA reviewer",
        pages=record["pages"]["pptx"],
        context="independent",
    )
    assert accepted["status"] == "accepted"
    assert accepted["checks"]["visual_review"] == "pass"


def test_free_kit_pure_python_place_and_recolor_without_com(tmp_path):
    runtime = core.json_read(core.ROOT / "config/tool_runtime.json")
    doc_py = runtime["python"]
    ws_env = {**__import__("os").environ, "FREE_WS": str(tmp_path / "free_ws"), "PYTHONIOENCODING": "utf-8"}
    free_kit = core.ROOT / ".agents/skills/ppt-effects/free-mode/free_kit.py"

    r1 = subprocess.run([doc_py, str(free_kit), "new", "unit_test"], capture_output=True, text=True, encoding="utf-8", env=ws_env, check=True)
    ws_dir = next((tmp_path / "free_ws").glob("*-unit_test"))
    subprocess.run([doc_py, str(free_kit), "add", str(ws_dir), "016"], capture_output=True, text=True, encoding="utf-8", env=ws_env, check=True)
    subprocess.run([doc_py, str(free_kit), "recolor", str(ws_dir), "效果16.pptx", "学术紫"], capture_output=True, text=True, encoding="utf-8", env=ws_env, check=True)
    recolored = next((ws_dir / "out").glob("效果16-*.pptx"))
    assert recolored.is_file()

    sample_img = core.ROOT / ".agents/skills/ppt-effects/docs/preview/效果1_湖景斜切滑入.jpg"
    subprocess.run([doc_py, str(free_kit), "place", str(ws_dir), str(recolored), "1", str(sample_img), "2", "2", "6"],
                   capture_output=True, text=True, encoding="utf-8", env=ws_env, check=True)
    placed = next((ws_dir / "out").glob("*-placed.pptx"))
    assert placed.is_file()
