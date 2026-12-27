"""Tests for publication sensitivity forest plot, programmatic + VLM visual QA, and STROBE LaTeX composer."""
from __future__ import annotations

from pathlib import Path

from PIL import Image

from epistat import visual_qa, writing_render
from epistat.model_runner import CallableRunner, ModelConfig, ModelRequest


def test_forest_plot_programmatic_and_vlm_visual_qa_and_clipping_detection(tmp_path: Path) -> None:
    branch_summary = {
        "data_sha256": "abcdef1234567890",
        "decision": "proceed",
        "branches": [
            {
                "branch_id": "primary_weighted",
                "role": "primary",
                "passed": True,
                "output": {"n_observed": 112, "estimate": 0.3935, "ci_low": 0.2654, "ci_high": 0.5216},
            },
            {
                "branch_id": "sens_trim_top1pct",
                "role": "sensitivity",
                "passed": True,
                "output": {"n_observed": 110, "estimate": 0.3880, "ci_low": 0.2580, "ci_high": 0.5180},
            },
        ],
    }
    png_path = tmp_path / "sensitivity_forest.png"
    plot_rec = visual_qa.render_sensitivity_forest_plot(
        branch_summary,
        png_path,
        title="NHANES 2015-2016 Subpopulation Prevalence & Sensitivity",
        x_label="Weighted Prevalence Proportion (95% CI)",
    )
    assert png_path.is_file()
    assert len(plot_rec["png_sha256"]) == 64

    # Pluggable VLM reviewer receives data URI + dimensions + expected metrics
    def mock_vlm(req: ModelRequest, cfg: ModelConfig) -> dict:
        assert req.user_payload["image_data_uri"].startswith("data:image/png;base64,")
        assert req.user_payload["image_dimensions"]["width"] >= 1000
        return {"decision": "accept", "issues": []}

    qa = visual_qa.run_visual_qa(
        png_path,
        caption="Primary vs trimmed-weight sensitivity prevalence",
        expected_numbers={"primary_estimate": 0.3935},
        vlm_runner=CallableRunner(ModelConfig(model="vlm-reviewer-v1"), mock_vlm),
    )
    assert qa["automated_visual_qa_passed"] is True
    assert qa["human_visual_signoff"] == "pending"
    assert qa["programmatic_audit"]["passed"] is True
    assert qa["vlm_review"]["decision"] == "accept"

    # Verify programmatic QA catches a completely blank/tiny defective image!
    tiny_blank = tmp_path / "blank_tiny.png"
    Image.new("RGB", (200, 100), color=(255, 255, 255)).save(tiny_blank)
    bad_qa = visual_qa.audit_figure_programmatic(tiny_blank)
    assert bad_qa["passed"] is False
    codes = {i["code"] for i in bad_qa["issues"]}
    assert "LOW_RESOLUTION" in codes
    assert "NEAR_BLANK_IMAGE" in codes


def test_data_chained_strobe_latex_contains_provenance_and_macros(tmp_path: Path) -> None:
    tex_path = tmp_path / "manuscript.tex"
    facts = {
        "est": {"display": "39.35%", "meaning": "Weighted prevalence", "source": "results/nhanes.json#/estimate", "source_sha256": "1234567890abcdef"},
        "denom": {"display": "112", "meaning": "Observed domain denominator", "source": "results/nhanes.json#/n_observed", "source_sha256": "1234567890abcdef"},
    }
    writing_render.write_data_chained_latex(
        tex_path,
        title="Complex Survey Prevalence Study",
        facts=facts,
        sections=[
            ("Abstract & Results", "Among n=112 observed women, prevalence was 39.35%."),
            ("Discussion", "Cross-sectional descriptive estimate; no causal inference."),
        ],
        caveats=["Observational cross-sectional design cannot establish causality."],
    )
    content = tex_path.read_text(encoding="utf-8")
    assert r"\newcommand{\epistatnum}[2]{#2}" in content
    assert "% PROVENANCE id=est display=39.35% source=results/nhanes.json#/estimate sha256=1234567890abcdef" in content
    assert r"\epistatnum{est}{39.35\%}" in content
    assert r"\section{Methodological Limitations and Mandatory Caveats}" in content
